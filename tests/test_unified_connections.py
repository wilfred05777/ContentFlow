import asyncio
from contextlib import asynccontextmanager
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

import pytest

from batch_manager import BatchManager
from config import BrowserConfig
from dashboard import create_app
from google_oauth import READ, GoogleConnection
from job_store import DEFAULT_NOTEBOOK_PROFILE, JobStore
from notebook_connections import NotebookConnections
from test_google_integration import CLIENT, vault
from test_quick_start import request, upload_url
from test_workspace import local_server


def test_continue_reuses_grant_and_cancelled_switch_preserves_it(tmp_path):
    opened, requests = [], []

    def google(url, *, data=None, token=None):
        requests.append(data["grant_type"])
        return {"access_token": "existing", "refresh_token": "offline", "expires_in": 3600, "scope": READ}

    connection = GoogleConnection(tmp_path / "oauth.dpapi", True, protect=vault, request=google,
                                  open_browser=lambda url: opened.append(url) or True)
    connection.configure(CLIENT)
    connection.begin(8765)
    auth = urlsplit(opened[-1])
    query = parse_qs(auth.query)
    assert auth.netloc == "accounts.google.com"
    assert query["scope"] == [READ] and "include_granted_scopes" not in query
    assert "connected" in connection.callback(query["state"][0], "code", "")
    connection.begin(8765)
    assert len(opened) == 1

    connection.begin(8765, replace=True)
    pending = parse_qs(urlsplit(opened[-1]).query)["state"][0]
    assert connection.status()["state"] == "authorizing"
    connection.cancel()
    assert connection.status()["state"] == "connected"
    assert "kept" in connection.status()["message"]
    connection.callback(pending, "late-code", "")
    assert requests == ["authorization_code"]

    connection.begin(8765, replace=True)
    switch = parse_qs(urlsplit(opened[-1]).query)["state"][0]
    connection.callback(switch, "", "access_denied")
    status = connection.status()
    assert status["state"] == "connected"
    assert "Google Sheets" in status["message"] and "Notebook" in status["message"]
    assert "403" in status["message"] and "Test users" in status["message"]
    assert connection.access_token() == "existing"

    connection.begin(8765, replace=True)
    connection.pending["deadline"] = 0
    assert connection.status()["state"] == "connected"
    assert "timed out" in connection.status()["message"]


def test_profile_selection_preserves_blocked_jobs_and_pins_live_batch(tmp_path, monkeypatch):
    import config

    monkeypatch.setattr(config, "ROOT", tmp_path)
    store = JobStore(tmp_path / "test.db")
    urls = ["https://example.com/old", "https://example.com/new"]
    store.import_records(1, [
        {"record_id": str(sequence), "sequence": sequence, "blog_keyword": "", "blog_url": url, "prompt": "Prompt"}
        for sequence, url in zip(("07", "08"), urls)
    ])
    blocked, new = store.jobs(1)
    historic = store.begin_batch(1, [blocked["id"]], 1)
    store.transition(blocked["id"], "blocked", error="Notebook capacity reached.")
    store.batch_status(historic, "finished")
    original = store.job(blocked["id"])
    opened = []

    @asynccontextmanager
    async def session(settings):
        opened.append(settings["notebook_profile"])
        raise RuntimeError("Simulated browser unavailable")
        yield

    async def run():
        manager = BatchManager(store, session)
        notebook = NotebookConnections(store, manager)
        key = notebook.rename("Authorized second profile")
        assert BrowserConfig().profile_path(key) != BrowserConfig().profile_path()
        assert BrowserConfig().profile_path().name == DEFAULT_NOTEBOOK_PROFILE
        assert notebook.selected() == DEFAULT_NOTEBOOK_PROFILE
        notebook.select(key)
        from execution_binding import record_check
        for ident in (key, DEFAULT_NOTEBOOK_PROFILE):
            BrowserConfig().profile_path(ident).mkdir(parents=True)
            record_check(store, ident, "ready", "synthetic@example.com")
        assert NotebookConnections(JobStore(store.path), manager).selected() == key
        store.save_settings({"batch_size": 5})
        assert notebook.selected() == key
        with pytest.raises(ValueError, match="Explicitly approve"):
            manager.start(1, [new["id"]])
        with pytest.raises(ValueError, match="different Notebook profile"):
            manager.start(1, [blocked["id"]], expected_profile=key)
        assert store.job(blocked["id"]) == original
        manager.start(1, [new["id"]], expected_profile=key)
        with pytest.raises(ValueError, match="active browser batch"):
            notebook.select(DEFAULT_NOTEBOOK_PROFILE)
        await manager.task
        assert opened == [key]
        notebook.select(DEFAULT_NOTEBOOK_PROFILE)
        with pytest.raises(ValueError, match="different Notebook profile"):
            manager.start(1, [new["id"]], expected_profile=DEFAULT_NOTEBOOK_PROFILE)
        assert store.job(blocked["id"]) == original

    asyncio.run(run())


def test_notebook_read_only_probe_reports_capacity_and_identity(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import notebook_connections as module

    class AccountLocator:
        def or_(self, other):
            return self

        def filter(self, *, visible):
            assert visible
            return self

        async def count(self):
            return 1

        async def get_attribute(self, attribute):
            return "Google Account: Operator (operator@example.com)"

    page = SimpleNamespace(url="https://notebook.google.com/", is_closed=lambda: False,
                           get_by_role=lambda *args, **kwargs: AccountLocator())
    seen = []

    class PageAdapter:
        def __init__(self, current, settings):
            assert current is page

        async def navigate(self, url):
            seen.append(url)

        async def check_account(self):
            pass

    async def capacity(current):
        assert current is page
        return "NOTEBOOK_LIMIT_REACHED"

    @asynccontextmanager
    async def context(settings):
        seen.append(settings["notebook_profile"])
        yield SimpleNamespace(pages=[page])

    monkeypatch.setattr(module, "NotebookPage", PageAdapter)
    monkeypatch.setattr(module, "interface_state", capacity)
    store = JobStore(tmp_path / "test.db")

    async def run():
        manager = BatchManager(store, None)
        notebook = NotebookConnections(store, manager, context=context)
        key = notebook.rename("Authorized profile")
        notebook.select(key)
        notebook.start()
        with pytest.raises(ValueError, match="Close the Notebook connection window"):
            notebook.select(DEFAULT_NOTEBOOK_PROFILE)
        await notebook.task
        assert seen == [key, "https://notebook.google.com/"]
        assert notebook.status()["state"] == "capacity"
        assert notebook.status()["account"] == "operator@example.com"
        notebook.select(DEFAULT_NOTEBOOK_PROFILE)
        assert notebook.status()["state"] == "untested"

    asyncio.run(run())


def test_changed_profile_invalidates_live_quick_approval(tmp_path, monkeypatch):
    import config
    import json

    monkeypatch.setattr(config, "ROOT", tmp_path)
    with local_server(create_app(tmp_path / "data/test.db", live=True)) as base:
        with urlopen(upload_url(base, 1, "Links.csv",
                               b"Sequence,Notebook URL\n19,https://notebook.google.com/notebook/1234\n"), timeout=5) as response:
            source = json.load(response)["id"]
        plan = request(base, "workspace/1/quick/preview", {
            "source_id": source, "sheet": 0, "operation": "queue_download",
            "columns": {"sequence": "A", "notebook_url": "B"},
        })
        original = request(base, "notebook/status")["selected"]
        assert plan["notebook_profile"] == original
        other = request(base, "notebook/profiles", {"name": "Other authorized profile"})["id"]
        request(base, f"notebook/profiles/{other}/select", {})
        with pytest.raises(HTTPError) as error:
            request(base, f'workspace/1/quick/{plan["id"]}/start',
                    {"rows": [2], "live_approval": True, "notebook_profile": original})
        assert "profile changed" in error.value.read().decode()
        assert request(base, "state")["jobs"] == []
