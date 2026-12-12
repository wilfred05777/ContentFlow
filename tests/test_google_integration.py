import asyncio
import hashlib
import json
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest

import config
import sheets_source
from dashboard import ProjectInput, create_app
from google_oauth import EMAIL, READ, WRITE, ExpiredConnection, GoogleConnection, desktop_client
from workspace_api import GoogleSource
from workflows import Workflow

CLIENT = {"installed": {"client_id": "test-1.apps.googleusercontent.com", "client_secret": "test_secret"}}
SHEET = "https://docs.google.com/spreadsheets/d/example12/edit#gid=7"


def vault(data, *, decrypt=False):
    # Mock the OS boundary without requiring a Windows desktop session.
    return data[::-1]


def test_oauth_client_scope_pkce_refresh_and_disconnect(tmp_path):
    requests, opened = [], []

    def google(url, *, data=None, token=None):
        requests.append((url, data, token))
        if data and data.get("grant_type") == "authorization_code":
            return {"access_token": "access", "refresh_token": "refresh", "expires_in": 0, "scope": READ + " " + EMAIL}
        if data and data.get("grant_type") == "refresh_token":
            return {"access_token": "new_access", "expires_in": 3600}
        if token:
            return {"email": "test@example.com", "email_verified": True}
        return {}

    path = tmp_path / "oauth.dpapi"
    connection = GoogleConnection(path, True, protect=vault, request=google,
                                  open_browser=lambda url: opened.append(url) or True)
    assert connection.status()["state"] == "not_configured"
    with pytest.raises(ValueError, match="Connect"):
        connection.access_token()
    with pytest.raises(ValueError, match="Desktop app"):
        desktop_client({"web": CLIENT["installed"]})
    connection.configure(CLIENT)
    assert b"test_secret" not in path.read_bytes()
    connection.begin(8765, identify=True)
    query = parse_qs(urlsplit(opened[0]).query)
    assert query["redirect_uri"] == ["http://127.0.0.1:8765/api/google/callback"]
    assert query["code_challenge_method"] == ["S256"]
    assert READ in query["scope"][0] and WRITE not in query["scope"][0].split()
    assert "invalid" in connection.callback("wrong-state", "test-code", "")
    assert requests == []
    assert "connected" in connection.callback(query["state"][0], "test-code", "")
    verifier = requests[0][1]["code_verifier"]
    import base64
    assert base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=") == query["code_challenge"][0]
    assert connection.status()["account"] == "test@example.com"
    assert connection.status()["state"] == "refresh_required"
    assert connection.access_token() == "new_access"
    assert connection.access_token() == "new_access"
    assert connection.status()["write_enabled"] is False
    connection.disconnect()
    assert connection.status()["state"] == "authorization_required"
    assert requests[-1][0].endswith("/revoke")


def test_expired_grant_requires_reconnect_and_demo_blocks(tmp_path):
    path = tmp_path / "oauth.dpapi"
    def refresh(*args, **kwargs):
        raise ExpiredConnection("Reconnect your account.")

    connection = GoogleConnection(path, True, protect=vault, request=refresh)
    connection.save({"client": CLIENT["installed"], "token": {"access_token": "test", "refresh_token": "test",
                    "scopes": [WRITE], "expires_at": 0}})
    with pytest.raises(ExpiredConnection):
        connection.access_token()
    assert connection.status()["state"] == "expired"
    assert connection.status()["write_scope"] and not connection.status()["write_enabled"]
    demo = GoogleConnection(path, False, protect=vault)
    assert demo.status()["state"] == "unavailable"
    with pytest.raises(ValueError, match="demo mode"):
        demo.configure(CLIENT)


def test_google_spreadsheet_permission_errors(monkeypatch):
    class Connection:
        def access_token(self, *, rejected=None):
            return "authorized-test"

    def reject(*args, **kwargs):
        raise HTTPError("https://sheets.googleapis.com", 403, "Forbidden", {}, None)

    monkeypatch.setattr(sheets_source, "urlopen", reject)
    with pytest.raises(ValueError, match="Access denied"):
        sheets_source.discover(SHEET, Connection())
    assert sheets_source.spreadsheet_identity(SHEET) == ("example12", 7)
    with pytest.raises(ValueError, match="ambiguous"):
        sheets_source.spreadsheet_identity(SHEET.replace("edit#", "edit?gid=12#"))


def test_guided_google_connection_and_quick_start_over_http(tmp_path, monkeypatch):
    from io import BytesIO
    from urllib.request import Request, urlopen
    from test_quick_start import request
    from test_workspace import local_server

    monkeypatch.setattr(config, "ROOT", tmp_path)
    app = create_app(tmp_path / "data/live.db", live=True)
    opened, grants = [], []

    def oauth(url, *, data=None, token=None):
        grants.append(data.get("grant_type", "revoke"))
        if "revoke" in url:
            return {}
        if data["grant_type"] == "authorization_code":
            return {"access_token": "short-lived", "refresh_token": "offline", "expires_in": 0, "scope": READ}
        return {"access_token": "refreshed", "expires_in": 3600}

    vault_path = tmp_path / "data/oauth.dpapi"
    app.state.google = GoogleConnection(vault_path, True, protect=vault, request=oauth,
                                        open_browser=lambda url: opened.append(url) or True)

    def sheets(request, timeout):
        assert request.get_header("Authorization") == "Bearer refreshed"
        if "/values/" in request.full_url:
            data = {"values": [["Topic", "Blog URL", "Sequence", "Prompt"],
                               ["Topic", "https://example.com/article", "12", "  Exact prompt  "]]}
        else:
            data = {"properties": {"title": "Example"}, "sheets": [{"properties": {
                "sheetType": "GRID", "sheetId": 7, "title": "Videos", "gridProperties": {"rowCount": 8, "columnCount": 4},
            }}]}
        return BytesIO(json.dumps(data).encode())

    monkeypatch.setattr(sheets_source, "urlopen", sheets)
    with local_server(app) as base:
        assert request(base, "google/status")["state"] == "not_configured"
        with urlopen(base, timeout=5) as response:
            html = response.read().decode()
        assert 'data-google="connect" type="button">Continue with Google' in html
        assert "console.cloud.google.com/auth/clients" in html
        upload = Request(base + "/api/google/client", method="PUT",
                         data=json.dumps({"document": json.dumps(CLIENT)}).encode(),
                         headers={"Content-Type": "application/json", "X-ContentFlow": "dashboard"})
        with urlopen(upload, timeout=5) as response:
            assert json.load(response)["state"] == "authorization_required"
        assert b"test_secret" not in vault_path.read_bytes()
        assert request(base, "google/connect", {})["state"] == "authorizing"
        auth = urlsplit(opened[-1])
        assert auth.netloc == "accounts.google.com"
        query = parse_qs(auth.query)
        assert query["scope"] == [READ] and "select_account" in query["prompt"][0]
        assert query["redirect_uri"] == [base + "/api/google/callback"]
        callback = query["redirect_uri"][0] + "?state=" + query["state"][0]
        with urlopen(callback + "&code=mock-code", timeout=5) as response:
            assert b"connected" in response.read()
        assert request(base, "google/status")["state"] == "refresh_required"
        discover = request(base, "workspace/1/google/discover", {"url": SHEET})
        assert discover["worksheets"][0]["sheetId"] == 7
        assert request(base, "google/status")["state"] == "connected"
        restarted = GoogleConnection(vault_path, True, protect=vault, request=oauth)
        assert restarted.access_token() == "refreshed"
        data = {"url": SHEET, "gids": [7]}
        assert request(base, "workspace/1/google/preview", data)["worksheets"][0]["name"] == "Videos"
        imported = request(base, "workspace/1/google", data)
        source = imported["id"]
        sheet = imported["worksheets"][0]["index"]
        columns = request(base, f"workspace/1/quick/source/{source}")["worksheets"][sheet]["suggested"]
        plan = request(base, "workspace/1/quick/preview", {
            "source_id": source, "sheet": sheet, "operation": "queue_video", "columns": columns,
        })
        assert plan["included"][0]["inputs"]["prompt"] == "  Exact prompt  "
        assert request(base, "google/disconnect", {})["state"] == "authorization_required"
        assert request(base, f"workspace/1/quick/source/{source}")["worksheets"][sheet]["name"] == "Videos"
        assert request(base, "google/connect", {})["state"] == "authorizing"
        state = parse_qs(urlsplit(opened[-1]).query)["state"][0]
        with urlopen(base + "/api/google/callback?state=" + state + "&error=admin_policy_enforced", timeout=5):
            pass
        assert "administrator" in request(base, "google/status")["message"]
        assert grants == ["authorization_code", "refresh_token", "revoke"]


def test_project_import_refresh_explore_and_workflow(tmp_path, monkeypatch):
    from io import BytesIO

    monkeypatch.setattr(config, "ROOT", tmp_path)
    app = create_app(tmp_path / "data/live.db", live=True)
    def endpoint(path):
        return next(route.endpoint for route in app.routes if route.path == "/api/" + path)
    prefix = "workspace/{project_id}/"
    data = {"value": "First source value"}
    calls = []
    def google(request, timeout):
        calls.append(request.full_url)
        if "/values/" not in request.full_url:
            payload = {"properties": {"title": "Example book"}, "sheets": [
                {"properties": {"sheetId": gid, "title": name, "sheetType": "GRID",
                                "gridProperties": {"rowCount": 1000, "columnCount": 26}}}
                for gid, name in [(7, "Reels example"), (12, "Other")]]}
        else:
            payload = {"values": [["Name", "Status"], [], [data["value"], "Ready"]]}
        return BytesIO(json.dumps(payload).encode())
    monkeypatch.setattr(sheets_source, "urlopen", google)
    monkeypatch.setattr(app.state.google, "access_token", lambda **_: "test-token")

    async def run():
        async with app.router.lifespan_context(app):
            store = app.state.store
            save = endpoint("projects/{project_id}")
            assert save(ProjectInput(name="Project", prefix="P", spreadsheet=SHEET, default_batch_size=3))["id"] == 2
            assert store.project(2)["default_batch_size"] == 3
            assert not calls
            assert endpoint(prefix + "sources")(2) == []
            discovered = endpoint(prefix + "google/discover")(2, GoogleSource(url=SHEET))
            assert [ws["sheetId"] for ws in discovered["worksheets"]] == [7, 12]
            selection = GoogleSource(url=SHEET, gids=[7, 12], use_for_project=True)
            preview = endpoint(prefix + "google/preview")(2, selection)
            assert preview["worksheets"][0]["counts"]["populated_records"] == 1
            assert endpoint(prefix + "sources")(2) == []
            imported = endpoint(prefix + "google")(2, selection)
            assert len(imported["worksheets"]) == 2
            assert store.project(2)["worksheet"] == "Reels example"
            before, = endpoint(prefix + "sources")(2)
            assert before["spreadsheet_id"] == "example12"
            data["value"] = "Refreshed"
            refreshed = endpoint(prefix + "google")(2, GoogleSource(url=SHEET.replace("gid=7", "gid=12"), gid=12))
            assert refreshed["id"] == imported["id"]
            assert refreshed["worksheets"][0]["index"] == 1
            source_id = imported["id"]
            assert len(endpoint(prefix + "sources")(2)) == 1
            assert endpoint(prefix + "sources")(1) == []
            explore = endpoint(prefix + "sources/{source_id}/{index}")
            tab = explore(2, source_id, 1)
            assert tab["summary"]["rows"] == 3 and tab["summary"]["blank_rows"] == 1
            assert tab["summary"]["grid_rows"] == 1000
            assert tab["rows"][2]["row"] == 3 and tab["rows"][2]["values"][0] == "Refreshed"
            assert explore(2, source_id, 0)["rows"][2]["values"][0] == "First source value"
            workflow = Workflow(name="Audit", source_id=source_id, sheet=1, header=1, start=2, target="A2:B3",
                                actions=[{"action": "audit"}])
            result = endpoint(prefix + "plan")(2, workflow)
            assert result["worksheet_gid"] == 12 and result["excluded"] == 1
            assert [r["row"] for r in result["included"]] == [3]
            saved = endpoint(prefix + "workflow")(2, workflow)
            save(ProjectInput(name="Project", prefix="P", default_workflow=saved["workflow"]), 2)
            assert store.project(2)["default_workflow"] == saved["workflow"]
            with pytest.raises(ValueError, match="belonging"):
                save(ProjectInput(name="FBE", prefix="FBE", default_workflow=saved["workflow"]), 1)

    asyncio.run(run())


def test_google_workspace_endpoints_reject_demo(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    app = create_app(tmp_path / "data/demo.db")

    async def run():
        async with app.router.lifespan_context(app):
            find = lambda suffix: next(r.endpoint for r in app.routes if r.path.endswith(suffix))
            assert find("/google/status")()["state"] == "unavailable"
            for operation in ("/google/discover", "/google/preview"):
                with pytest.raises(ValueError, match="demo mode"):
                    find(operation)(1, GoogleSource(url=SHEET, gids=[7]))

    asyncio.run(run())
