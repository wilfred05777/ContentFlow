"""Record Manager HTTP acceptance using isolated data and external fixtures."""
import json
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

import config
import workspace_api
from dashboard import create_app
from datasets import worksheet
from test_quick_start import request, upload_url
from test_workspace import local_server

PATH = "workspace/1/"


def upload(base, count):
    csv = "Topic,Blog URL,Sequence,Prompt\n" + "".join(
        f"Topic {n},https://example.com/{n},{n},Prompt about record {n}\n" for n in range(1, count + 1))
    with urlopen(upload_url(base, 1, "Records.csv", csv.encode()), timeout=5) as response:
        return json.load(response)["id"]


def params(source, **fields):
    return dict(source_id=source, sheet=0, operation="queue_video",
                columns={"label": "A", "source_url": "B", "sequence": "C", "prompt": "D"}) | fields


def preview(base, data):
    return request(base, PATH + "quick/preview?paged=true", data)


def edit(base, plan, row, values):
    req = Request(base + "/api/" + PATH + f"quick/records/{row}", method="PUT",
                  data=json.dumps({"plan_id": plan["id"], "values": values}).encode(),
                  headers={"X-ContentFlow": "dashboard", "Content-Type": "application/json"})
    with urlopen(req, timeout=5) as response:
        return json.load(response)


def test_pages_status_ranges_and_large_selection(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    app = create_app(tmp_path / "data/test.db")
    with local_server(app) as base:
        store = app.state.store
        source = upload(base, 132)
        store.import_records(1, [
            {"record_id": "8", "sequence": "07", "blog_keyword": "", "blog_url": "https://example.com/7", "prompt": "Prompt"}
        ])
        job, = store.jobs(1)
        store.transition(job["id"], "blocked", error="You have reached the maximum number of notebooks.")
        config_data = params(source)
        snapshot = preview(base, config_data)
        path = PATH + f'quick/{snapshot["id"]}/records'
        for size in (10, 25, 50, 100):
            result = request(base, path + f"?size={size}")
            assert result["total"] == 132 and len(result["records"]) == size
            assert result["pages"] == (132 + size - 1) // size
        last = request(base, path + "?size=100&page=2")
        assert [record["row"] for record in last["records"]] == list(range(102, 134))
        searched = request(base, path + "?search=record%20132")
        assert searched["total"] == 1 and searched["records"][0]["row"] == 133
        blocked = request(base, path + "?status=blocked")
        record, = blocked["records"]
        assert record["row"] == 8 and record["job"]["id"] == job["id"]
        assert "maximum number" in record["job"]["error"]
        assert record["kind"] == "registered" and record["findings"] == ["Existing job registered."]

        limited = preview(base, config_data | {"row_target": "8–10, 20, 30–32"})
        actual = request(base, PATH + f'quick/{limited["id"]}/records')
        assert [record["row"] for record in actual["records"]] == [8, 9, 10, 20, 30, 31, 32]

        def run(data, rows):
            route = PATH + f'quick/{data["id"]}/run'
            result = request(base, route, {"rows": rows})
            deadline = time.monotonic() + 5
            while request(base, "state")["batch"]["status"] == "running" and time.monotonic() < deadline:
                time.sleep(.04)
            return result

        store.save_settings({"pacing_seconds": 0})
        one = run(snapshot, [2, 3, 4])
        assert [len(batch) for batch in one["groups"]] == [1, 1, 1]
        assert [store.job(ids[0])["status"] for ids in one["groups"]] == ["completed", "pending", "pending"]
        file_id = one["job_ids"][0]
        file = Request(base + f"/api/projects/1/downloads/{file_id}", headers={"Range": "bytes=0-7"})
        with urlopen(file, timeout=5) as response:
            assert response.status == 206 and response.read().endswith(b"ftyp")
        with pytest.raises(HTTPError) as error:
            urlopen(base + f"/api/projects/2/downloads/{file_id}", timeout=5)
        assert error.value.code == 404
        with store.transaction() as db:
            data = json.loads(db.execute("SELECT sheets FROM data_sources WHERE id=?", (source,)).fetchone()[0])
            data[0]["rows"][2][2] = "07"
            db.execute("UPDATE data_sources SET sheets=? WHERE id=?", (json.dumps(data), source))
        with pytest.raises(HTTPError) as error:
            request(base, "batches", {"project_id": 1, "ids": one["groups"][1]})
        assert "source row changed" in error.value.read().decode()
        assert store.job(one["groups"][1][0])["status"] == "pending"
        refreshed = preview(base, config_data | {"row_target": "3"})
        changed_row, = request(base, PATH + f'quick/{refreshed["id"]}/records')["records"]
        assert changed_row["inputs"]["sequence"] == "07"
        assert changed_row["job"]["id"] == one["groups"][1][0]
        thirty = preview(base, params(source, batch_size=10, concurrency=3))
        plan = run(thirty, list(range(20, 50)))
        assert [len(batch) for batch in plan["groups"]] == [10, 10, 10]
        assert len({ids for batch in plan["groups"] for ids in batch}) == 30
        with pytest.raises(HTTPError) as error:
            request(base, PATH + f'quick/{snapshot["id"]}/run', {"rows": [2, 3, 5]})
        assert error.value.code == 400
        with pytest.raises(HTTPError) as error:
            preview(base, params(source, batch_size=1, concurrency=2))
        assert error.value.code == 400


def test_local_edits_and_read_only_refresh_conflict(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    app = create_app(tmp_path / "data/test.db", live=True)
    url = "https://docs.google.com/spreadsheets/d/example123/edit"
    rows = [["Topic", "Blog URL", "Sequence", "Prompt"], ["Original", "https://example.com/old", "12", "Imported prompt"]]

    def sheet(values):
        return worksheet("Records", values) | {"gid": 7}

    with local_server(app) as base:
        source = workspace_api.register_google(app.state.store, 1, url, "Workbook", [sheet(rows)])["id"]
        data = params(source)
        old = preview(base, data)
        assert edit(base, old, 2, {"prompt": "  Local prompt\nSecond line  ", "source_url": "invalid"})["edited"]
        with pytest.raises(HTTPError) as error:
            request(base, PATH + f'quick/{old["id"]}/run', {"rows": [2], "live_approval": True})
        assert "local edits changed" in error.value.read().decode()
        invalid = preview(base, data)
        page = request(base, PATH + f'quick/{invalid["id"]}/records')
        record, = page["records"]
        assert record["kind"] == "invalid" and record["inputs"]["prompt"] == "  Local prompt\nSecond line  "
        assert record["values"]["prompt"] == "Imported prompt"
        assert edit(base, invalid, 2, {"prompt": "  Local prompt\nSecond line  ", "source_url": "https://example.com/local"})["edited"]
        valid = preview(base, data)
        row, = request(base, PATH + f'quick/{valid["id"]}/records')["records"]
        assert row["kind"] == "eligible" and row["inputs"]["source_url"].endswith("/local")
        assert edit(base, valid, 2, {"label": "Local topic"})["edited"]
        with pytest.raises(HTTPError) as error:
            request(base, PATH + f'quick/{valid["id"]}/records')
        assert "local edits changed" in error.value.read().decode()
        updated = preview(base, data)
        row, = request(base, PATH + f'quick/{updated["id"]}/records')["records"]
        assert row["inputs"]["prompt"] == "  Local prompt\nSecond line  "
        assert row["inputs"]["source_url"].endswith("/local") and row["inputs"]["label"] == "Local topic"

        incoming = [rows[0], ["Changed source", "https://example.com/new", "12", "New source prompt"]]
        calls = []

        def refresh(actual_url, gids, connection):
            calls.append((actual_url, gids))
            return "Workbook", [sheet(incoming)]

        monkeypatch.setattr(workspace_api, "fetch_worksheets", refresh)
        assert request(base, PATH + f"quick/source/{source}/0/refresh", {}) == {"changed": 1, "rows": [2]}
        assert calls == [(url, [7])]
        conflict = preview(base, data)
        row, = request(base, PATH + f'quick/{conflict["id"]}/records')["records"]
        assert row["kind"] == "invalid" and row["conflict"] and conflict["override_conflicts"] == 1
        assert row["inputs"]["prompt"] == "New source prompt"
        assert row["local_values"]["prompt"] == "  Local prompt\nSecond line  "
        assert edit(base, conflict, 2, {}) == {"row": 2, "edited": False}
        reset = preview(base, data)
        row, = request(base, PATH + f'quick/{reset["id"]}/records')["records"]
        assert row["kind"] == "eligible" and row["inputs"]["source_url"] == "https://example.com/new"
        assert request(base, "state")["jobs"] == []


def test_external_completion_on_refresh(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    app = create_app(tmp_path / "test.db", live=True)
    rows = [["Blog keyword", "Blog URL", "Sequence", "Prompt", "Edited video", "Notebook", "Location"],
            ["First", "https://example.com/31", "31", "  Original  ", "", "", "Studio"],
            ["Next", "https://example.com/32", "32", "Next prompt", "", "", ""]]

    def sheet():
        return worksheet("Reels FBE", rows) | {"gid": 7}

    with local_server(app) as base:
        url = "https://docs.google.com/spreadsheets/d/example123/edit"
        source = workspace_api.register_google(app.state.store, 1, url, "Workbook", [sheet()])["id"]
        assert len(preview(base, params(source))["sequences_by_row"]) == 2
        rows[1][4] = "https://drive.google.com/file/d/example/view"
        monkeypatch.setattr(workspace_api, "fetch_worksheets", lambda *_: ("Workbook", [sheet()]))
        assert request(base, PATH + f"quick/source/{source}/0/refresh", {})["changed"] == 1
        plan = preview(base, params(source))
        assert plan["sequences_by_row"] == {"3": "32"}
        path = PATH + f"quick/{plan['id']}/"
        record, = request(base, path + "records?status=external")["records"]
        assert record["metadata"] == {"video_url": rows[1][4], "location": "Studio"}
        with pytest.raises(HTTPError):
            request(base, path + "run", {"rows": [2], "live_approval": True})
        info = request(base, PATH + "production")
        assert info["counts"]["external"] == info["progress"]["remaining"] == 1
        assert not info["counts"]["downloaded"] and not app.state.store.jobs(1)
        from production import job_has_external_video
        store = app.state.store
        store.import_records(1, [dict(record_id="2", sequence="31", blog_keyword="First",
                                      blog_url=rows[1][1], prompt=rows[1][3])])
        with store.transaction() as db:
            db.execute("UPDATE production_records SET job_id=1 WHERE source_id=? AND physical_row=2", (source,))
            assert job_has_external_video(db, 1)
        linked, = request(base, PATH + "production?status=external")["rows"]
        assert linked["status"] == "pending" and "downloaded" not in linked["tags"]


def test_external_link_allows_explicit_existing_download_only(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    with local_server(create_app(tmp_path / "demo.db")) as base:
        csv = (b"Topic,Blog URL,Sequence,Prompt,Video URL,Notebook URL\n"
               b"Topic,https://example.com/article,12,Prompt,https://example.com/movie,"
               b"https://notebook.google.com/notebook/abc-123\n")
        with urlopen(upload_url(base, 1, "Records.csv", csv), timeout=5) as response:
            source = json.load(response)["id"]
        sheet = request(base, PATH + f"quick/source/{source}")["worksheets"][0]
        assert sheet["suggested"]["source_url"] == "B"
        assert not preview(base, params(source))["sequences_by_row"]
        config_data = params(source, operation="queue_download", columns={"sequence": "C", "notebook_url": "F"})
        assert preview(base, config_data)["sequences_by_row"] == {"2": "12"}


def test_reported_fbe_completion_uses_sequence_not_row(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    app = create_app(tmp_path / "test.db", live=True)
    rows = [["Blog keyword", "Blog URL", "Sequence", "Prompt", "Edited video", "Notebook", "Location"],
            ["Unfinished", "https://example.com/34", "34", "Exact prompt"],
            ["Completed", "https://example.com/15", "15", "Original", "https://drive.google.com/file/d/example/view"]]
    with local_server(app) as base:
        source = workspace_api.register_google(app.state.store, 1,
            "https://docs.google.com/spreadsheets/d/example123/edit", "Book",
            [worksheet("Reels FBE", rows) | {"gid": 7}])["id"]
        plan = preview(base, params(source))
        assert plan["sequences_by_row"] == {"2": "34"}
        external, = request(base, PATH + "production?status=external")["rows"]
        assert external["sequence"] == "15" and external["external_video"]
        stale = [rows[0], rows[2][:4], rows[1]]
        copy = workspace_api.register_google(app.state.store, 1,
            "https://docs.google.com/spreadsheets/d/example456/edit", "Copy",
            [worksheet("Reels FBE", stale) | {"gid": 8}])["id"]
        assert preview(base, params(copy))["sequences_by_row"] == {"3": "34"}
        assert not app.state.store.jobs(1)
