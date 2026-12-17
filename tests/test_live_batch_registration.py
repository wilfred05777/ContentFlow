"""Exercise live approval and persistence with a synthetic workbook and local browser doubles."""
import asyncio
import io
import json
import time
from contextlib import asynccontextmanager
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest
from openpyxl import Workbook

import config
from batch_manager import AccountBlocked
from dashboard import create_app
from demo_workflow import DemoPage, demo_session
from job_store import DEFAULT_NOTEBOOK_PROFILE
from execution_binding import record_check
from test_quick_start import notebook, request, upload_url
from test_workspace import local_server


URL = "https://example.com/"
ROWS = list(range(2, 12))
PROFILE = DEFAULT_NOTEBOOK_PROFILE


def prompt(sequence):
    return f"  Synthetic instruction {sequence}.\nSecond line!  "


def project_preview(base, size=1, concurrency=1):
    p = request(base, "projects", {"name": "Synthetic Bendigo", "prefix": "TJMB", "output_dir": "output/TJMB"})["id"]
    book = Workbook()
    sheet = book.active
    sheet.title = "Video Prompts"
    sheet.append(["Website URL", "Target Keyword", "Video Generation Prompt", "Existing Video", "Gemini Raw Video Link"])
    for sequence in range(10, 20):
        sheet.append([URL, f"Topic {sequence}", prompt(sequence), None, None if sequence % 2 else "   "])
    with io.BytesIO() as raw:
        book.save(raw)
        with urlopen(upload_url(base, p, "Synthetic_Video_Prompts.xlsx", raw.getvalue()), timeout=5) as response:
            source = json.load(response)["id"]
    path = f"workspace/{p}/quick/"
    plan = request(base, path + "preview", {
        "source_id": source, "sheet": 0, "operation": "queue_video", "header": 1, "start": 2,
        "columns": {"source_url": "A", "label": "B", "prompt": "C", "notebook_url": "E"},
        "sequence_start": 10, "row_target": "1–11", "batch_size": size, "concurrency": concurrency,
    })
    return p, path + plan["id"] + "/run", plan


def wait_for_batch(store, batch, expected="finished"):
    # Ten sequential jobs persist each checkpoint and validate each MP4 on disk.
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        status = store.rows("SELECT status FROM batches WHERE id=?", (batch,))[0]["status"]
        if status != "running":
            assert status == expected
            return
        time.sleep(.025)
    pytest.fail(f"Synthetic batch {batch} did not finish.")


@pytest.mark.parametrize("size,concurrency", [(1, 1), (10, 1), (10, 3), (10, 10)])
def test_live_approval_with_repeated_urls_and_blank_notebooks(tmp_path, monkeypatch, size, concurrency):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    launches, produced = [], []

    class Page(DemoPage):
        async def rename(self, name):
            self.sequence = int(name.split("-", 1)[0])

        async def download(self, title, target):
            produced.append((self.sequence, self.source, self.prompt, target))
            await super().download(title, target)

    @asynccontextmanager
    async def session(settings):
        assert (settings["batch_size"], settings["concurrency"], settings.get("notebook_profile", PROFILE)) == (size, concurrency, PROFILE)
        active = 0
        ready = asyncio.Event()
        peaks = []
        launches.append(peaks)

        class Browser:
            @asynccontextmanager
            async def job_page(self):
                nonlocal active
                active += 1
                peaks.append(active)
                if active == concurrency:
                    ready.set()
                try:
                    await asyncio.wait_for(ready.wait(), 5)
                    yield Page()
                finally:
                    active -= 1

        yield Browser()

    app = create_app(tmp_path / "test.db", live=True, session=session)
    with local_server(app) as base:
        config.BrowserConfig().profile_path(PROFILE).mkdir(parents=True)
        record_check(app.state.store, PROFILE, "ready", "synthetic@example.com")
        p, route, plan = project_preview(base, size, concurrency)
        store = app.state.store
        store.save_settings({"pacing_seconds": 0})
        assert plan["notebook_profile"] == PROFILE
        assert not plan["invalid"] and not plan["skipped"]
        assert [item["row"] for item in plan["included"]] == ROWS
        assert [item["inputs"]["sequence"] for item in plan["included"]] == [str(n) for n in range(10, 20)]
        assert all(not item["inputs"]["notebook_url"] for item in plan["included"])
        with pytest.raises(HTTPError) as denied:
            request(base, route, {"rows": ROWS})
        assert denied.value.code == 403
        assert not store.jobs(p) and not launches

        approval = {"rows": ROWS, "live_approval": True, "notebook_profile": PROFILE}
        result = request(base, route, approval)
        assert [len(group) for group in result["groups"]] == [size] * (10 // size)
        wait_for_batch(store, result["batch_id"])
        assert request(base, route, approval) == result
        remaining = store.jobs(p)[size:]
        assert all(job["status"] == "pending" and job["notebook_url"] is None for job in remaining)
        for group in result["groups"][1:]:
            batch = request(base, "batches", {"ids": group, "project_id": p, "live_approval": True, "notebook_profile": PROFILE,
                                              "selection_revision": plan["selection_revision"]})
            wait_for_batch(store, batch["id"])
        assert len(launches) == 10 // size and all(max(peak) == concurrency for peak in launches)
        assert not store.jobs(1)
        jobs = store.jobs(p)
        assert len(jobs) == 10 and all(job["status"] == "completed" for job in jobs)
        assert len({job["notebook_url"] for job in jobs}) == 10
        assert len(produced) == 10
        assert len(store.rows("SELECT * FROM events WHERE status='notebook_profile' AND detail=?", (PROFILE,))) == 10 // size
        for seq, source, exact_prompt, path in sorted(produced):
            assert source == URL and exact_prompt == prompt(seq)
            assert path == tmp_path / "output" / "TJMB" / f"{seq}-TJMB-Demo video.mp4"
        assert request(base, "state")["project_batch"] is None
        assert request(base, f"state?project_id={p}")["project_batch"]["status"] == "finished"


def test_registration_rolls_back_the_entire_approval_on_batch_insert_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    app = create_app(tmp_path / "test.db", session=demo_session)
    with local_server(app) as base:
        p, route, plan = project_preview(base)
        store = app.state.store
        store.save_settings({"pacing_seconds": 0})
        original = store.register_batch

        def fail_after_insert(db, project_id, ids, limit, **kwargs):
            original(db, project_id, ids, limit, **kwargs)
            records = db.execute("SELECT notebook_url FROM jobs WHERE project_id=?", (p,)).fetchall()
            assert len(records) == 10 and all(row["notebook_url"] is None for row in records)
            db.execute("UPDATE jobs SET notebook_url=? WHERE project_id=?", (notebook(100), p))

        monkeypatch.setattr(store, "register_batch", fail_after_insert)
        with pytest.raises(HTTPError) as conflict:
            request(base, route, {"rows": ROWS})
        assert conflict.value.code == 409 and "notebook is already associated" in conflict.value.read().decode()
        assert not store.jobs(p) and not store.rows("SELECT * FROM batches")
        plans = store.rows("SELECT id,approved_at,result FROM execution_plans WHERE project_id=?", (p,))
        assert plans == [{"id": plan["id"], "approved_at": None, "result": None}]
        assert app.state.manager.task is None

        monkeypatch.setattr(store, "register_batch", original)
        result = request(base, route, {"rows": ROWS})
        wait_for_batch(store, result["batch_id"])
        assert len(store.jobs(p)) == 10
        assert len(store.rows("SELECT * FROM batches")) == 1
        with pytest.raises(HTTPError) as prefix:
            request(base, "projects", {"name": "Duplicate", "prefix": "TJMB"})
        assert prefix.value.code == 409 and "project prefix is already in use" in prefix.value.read().decode()


def test_stale_sequence_and_existing_output_have_distinct_recovery(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    app = create_app(tmp_path / "test.db", session=demo_session)
    with local_server(app) as base:
        p, route, _ = project_preview(base)
        store = app.state.store
        store.save_settings({"pacing_seconds": 0})
        store.import_records(p, [{"record_id": "other", "sequence": "11", "blog_keyword": "Registered",
                                  "blog_url": URL, "prompt": "Keep the original job."}])
        with pytest.raises(HTTPError) as sequence:
            request(base, route, {"rows": ROWS})
        assert "Sequence 11 is already registered for this project" in sequence.value.read().decode()
        assert [job["sequence"] for job in store.jobs(p)] == ["11"]
        assert not store.rows("SELECT * FROM batches")

        output = tmp_path / "data" / "demo" / "output" / "TJMB" / "10-TJMB-Demo video.mp4"
        output.parent.mkdir(parents=True)
        original = DemoPage()
        asyncio.run(original.download("Demo video", output))
        saved = output.read_bytes()
        result = request(base, route, {"rows": [2]})
        wait_for_batch(store, result["batch_id"])
        job = store.job(result["job_ids"][0])
        assert job["status"] == "blocked" and "output filename already exists" in job["error"]
        assert output.read_bytes() == saved


def test_capacity_marks_batch_blocked_and_leaves_later_groups_pending(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)

    class Browser:
        @asynccontextmanager
        async def job_page(self):
            yield Page()

    class Page(DemoPage):
        async def check_account(self, **_):
            raise AccountBlocked("Notebook capacity reached for this account.")

    @asynccontextmanager
    async def session(settings):
        yield Browser()

    app = create_app(tmp_path / "test.db", live=True, session=session)
    with local_server(app) as base:
        config.BrowserConfig().profile_path(PROFILE).mkdir(parents=True)
        record_check(app.state.store, PROFILE, "ready", "synthetic@example.com")
        p, route, _ = project_preview(base)
        result = request(base, route, {"rows": ROWS, "live_approval": True, "notebook_profile": PROFILE})
        store = app.state.store
        wait_for_batch(store, result["batch_id"], expected="blocked")
        first, *remaining = store.jobs(p)
        assert first["status"] == "blocked" and "capacity" in first["error"]
        assert all(job["status"] == "pending" and job["batch_id"] is None for job in remaining)
        assert {row["detail"] for row in store.rows("SELECT detail FROM events WHERE status='notebook_profile'")} == {PROFILE}
