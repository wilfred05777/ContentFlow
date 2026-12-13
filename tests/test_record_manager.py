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
