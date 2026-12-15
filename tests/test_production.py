import csv
import io
import json
import sqlite3
import time
from email.message import Message
from urllib.request import urlopen

import pytest
import config
import sheets_source
from dashboard import create_app
from datasets import worksheet
from job_store import JobStore, SCHEMA, WORKSPACE_SCHEMA, GOOGLE_SCHEMA
from production import ledger
from test_quick_start import request, upload_url, workbook
from test_record_manager import PATH, upload, params, preview, edit
from test_workspace import local_server
from workspace_api import register_google


def test_reject_premature_completion(tmp_path):
    store = JobStore(tmp_path / "test.db")
    store.import_records(1, [dict(record_id="42", sequence="01", blog_keyword="", blog_url="https://example.com",
                                  prompt="hello")])
    with pytest.raises(ValueError, match="registered"):
        store.transition(1, "completed")
    assert store.job(1)["status"] == "pending"


def test_backup_before_upgrade_and_idempotent_restart(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as db:
        db.executescript(SCHEMA + WORKSPACE_SCHEMA + GOOGLE_SCHEMA)
        db.execute("INSERT INTO projects VALUES (1,'Project','XX','','','{}','output/XX')")
        db.execute("INSERT INTO data_sources VALUES (1,1,'Sheet','csv','hash',?,NULL,NULL)",
                   (json.dumps([worksheet("Sheet", [["Topic"], ["Original"]])]),))
    store = JobStore(path)
    backup = path.with_suffix(".pre-v033.db")
    with sqlite3.connect(backup) as db:
        assert not db.execute("SELECT name FROM sqlite_master WHERE name='production_records'").fetchone()
        assert db.execute("SELECT COUNT(*) FROM data_sources").fetchone()[0] == 1
    rows = store.rows("SELECT * FROM production_records")
    assert len(rows) == 2 and JobStore(path).rows("SELECT * FROM production_records") == rows
    assert len(list(tmp_path.glob("*pre-v033*"))) == 1


def test_production_and_export_after_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    path = tmp_path / "db.db"
    app = create_app(path)
    with local_server(app) as base:
        app.state.store.save_settings({"pacing_seconds": 0})
        source = upload(base, 3)
        plan = preview(base, params(source))
        edit(base, plan, 2, {"prompt": "  Exact\nprompt!  "})
        plan = preview(base, params(source))
        result = request(base, PATH + "quick/" + plan["id"] + "/run", {"rows": [2, 3]})
        for _ in range(100):
            if app.state.store.job(result["job_ids"][0])["status"] == "completed":
                break
            time.sleep(.05)
        first = request(base, PATH + "production")
        assert first["counts"] == dict(total=3, ready=1, pending=1, running=0, generating=0,
                                       completed=1, downloaded=1, failed=0, blocked=0)
        assert first["activity"][0]["submitted"] == first["activity"][0]["downloads"] == 1
        app.state.store.save_settings({"notebook_profile": "other", "notebook_profiles": {"other": "Other"}})
    app = create_app(path)
    with local_server(app) as base:
        filtered = PATH + "production?status=completed&account=contentflow&batch=" + str(result["batch_id"])
        data = request(base, filtered)
        assert data["counts"]["total"] == 1 and data["activity"][0]["created"] == 1
        assert data["rows"][0]["uid"] == first["rows"][0]["uid"]
        assert request(base, PATH + "production?account=other")["counts"]["total"] == 0
        with urlopen(base + "/api/" + filtered + "&export=true", timeout=5) as response:
            exported, = csv.DictReader(io.StringIO(response.read().decode("utf-8-sig")))
        assert exported["Generation prompt"] == "  Exact\nprompt!  "
        assert exported["Actual filename"].endswith(".mp4") and int(exported["File size"]) > 0
        assert exported["Account profile"] == "Original Notebook profile"
        plan = preview(base, params(source))
        assert request(base, PATH + "quick/" + plan["id"] + "/records?status=downloaded")["eligible_rows"] == [4]


def test_public_and_private_access(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    url = "https://docs.google.com/spreadsheets/d/test/edit#gid=7"
    mime = Message()
    mime["Content-Type"] = "text/csv"

    def read(target, timeout):
        assert target == "https://docs.google.com/spreadsheets/d/test/export?format=csv&gid=7"
        response = io.BytesIO(b"Topic,Sequence\nExample,27\n")
        response.headers = mime
        response.geturl = lambda: target
        return response

    monkeypatch.setattr(sheets_source, "urlopen", read)
    app = create_app(tmp_path / "fixture.db", live=True)
    with local_server(app) as base:
        info = request(base, PATH + "google/discover", dict(url=url, public=True))
        assert info["public"] and info["gid"] == 7
        source = request(base, PATH + "google", dict(url=url, public=True, gids=[7]))
        assert source["worksheets"][0]["gid"] == 7
        mime.replace_header("Content-Type", "text/html")
        with pytest.raises(ValueError, match="Private"):
            sheets_source.public_sheet(url)
        from urllib.error import HTTPError
        with pytest.raises(HTTPError) as err:
            request(base, PATH + "google/discover", dict(url=url, public=True))
        assert b"connect Google Sheets" in err.value.read()


def test_refresh_moves_identity_and_edit(tmp_path):
    store = JobStore(tmp_path / "test.db")
    url = "https://docs.google.com/spreadsheets/d/test/edit#gid=7"
    rows = [["Topic","Blog URL","Sequence","Prompt"], ["A","https://example.com","1","First"],
            ["B","https://example.com","2","Second"]]
    def save():
        register_google(store, 1, url, "Book", [dict(worksheet("Sheet", rows), gid=7)])
    save()
    from quick_video import record_hash
    with store.transaction() as db:
        db.execute("INSERT INTO record_overrides VALUES (1,0,2,?,?)",
                   (record_hash(rows[1]), json.dumps({"prompt":"edited"})))
    before = list(ledger(store, 1))
    rows[1], rows[2] = rows[2], rows[1]
    save()
    after = list(ledger(store, 1))
    assert before[0]["uid"] == after[1]["uid"]
    assert after[1]["prompt"] == "edited" and after[1]["physical_row"] == 3


def test_expired_sheets_never_needed_for_saved_workbook(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    path = tmp_path / "local.db"
    app = create_app(path, live=True)
    with local_server(app) as base:
        with urlopen(upload_url(base, 1, "fixture.xlsx", workbook()), timeout=5) as result:
            source = json.load(result)["id"]
    app = create_app(path, live=True)
    monkeypatch.setattr(app.state.google, "status", lambda: {"state":"expired"})
    monkeypatch.setattr(app.state.google, "access_token", lambda **kw: pytest.fail("Unexpected OAuth request"))
    with local_server(app) as base:
        assert request(base, "google/status")["state"] == "expired"
        assert preview(base, params(source, sheet=1))["source"] == "fixture.xlsx"
        connected = request(base, "notebook/status")["selected"]
        assert request(base, "notebook/disconnect", {})["state"] == "disconnected"
        assert request(base, "notebook/profiles/" + connected + "/select", {})["state"] == "untested"
        assert request(base, PATH + "production")["counts"]["total"] > 0

