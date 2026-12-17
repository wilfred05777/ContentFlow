import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import pytest

import config
from availability import current, observe, require_generation, restriction
from batch_manager import AccountBlocked, BatchManager
from dashboard import create_app
from demo_workflow import DemoPage, demo_session
from job_store import JobStore
from test_quick_start import request
from test_record_manager import upload, params
from test_workspace import local_server


def test_restart_mapping_metadata_readiness(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    path = tmp_path / "test.db"
    with local_server(create_app(path)) as base:
        data = params(upload(base, 100), metadata={"status":"A"})
        plan = request(base, "workspace/1/quick/preview", data)
        assert plan["included"][0]["metadata"] == {"status":"Topic 1"}
    with local_server(create_app(path)) as base:
        assert request(base, "workspace/1/quick/preset")["metadata"] == data["metadata"]
        route = "workspace/1/quick/" + plan["id"]
        result = request(base, route + "/records?size=10&page=10&sort=sequence")
        assert result["total"] == 100 and result["records"][-1]["row"] == 101
        assert request(base, route + "/readiness", {"rows":[2,101]})["ready"]
        assert not request(base,"state")["jobs"]


def test_restriction_scope_and_redaction(tmp_path):
    store = JobStore(tmp_path / "test.db")
    settings = dict(verified_account="a@example.com", notebook_profile="fixture")
    notice = restriction("PRIVATE Weekly usage limit reached. Resets at 2026-12-18T01:00:00+08:00")
    assert notice == dict(kind="weekly",message="Weekly usage limit reached",reset="2026-12-17T17:00:00+00:00")
    observe(store, settings, notice)
    with JobStore(store.path).transaction() as db:
        assert current(db,"A@example.com")["kind"] == "weekly"
        with pytest.raises(ValueError):
            require_generation(db,"A@example.com")
        require_generation(db,"b@example.com")
    assert restriction("AI usage limit reached")["reset"] is None
    assert not restriction("Notebook capacity reached")


def seeded(tmp_path, monkeypatch, count=1):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    store = JobStore(tmp_path / "data" / "demo.db")
    store.save_settings({"pacing_seconds":0,"concurrency":1})
    store.import_records(1,[dict(record_id=str(i),sequence=f"{i:02}",blog_keyword="Topic",
        blog_url=f"https://example.com/{i}",prompt="  Keep this!  ") for i in range(1,count+1)])
    return store


@pytest.mark.parametrize("checkpoint", ["generation_intent","generation_submitted","video_ready","downloading","downloaded"])
def test_recovery_never_repeats_submission(tmp_path, monkeypatch, checkpoint):
    store = seeded(tmp_path,monkeypatch)
    async def run():
        manager = BatchManager(store,demo_session,live=False)
        manager.start(1,[1])
        await manager.task
        job = store.job(1)
        target = Path(job["output_path"])
        assert target.exists()
        target.unlink()
        if checkpoint != "downloaded":
            store.transition(1,"blocked",checkpoint=checkpoint)
        async def forbidden(*args):
            raise AssertionError("Duplicate generation")
        monkeypatch.setattr(DemoPage,"submit_generation",forbidden)
        restarted = BatchManager(JobStore(store.path),demo_session,live=False)
        restarted.start(1,[1])
        await restarted.task
        assert store.job(1)["status"] == "completed" and target.exists()
        with pytest.raises(ValueError):
            restarted.start(1,[1])
        assert len(store.rows("SELECT * FROM events WHERE status='generation_confirmed'")) == 1
    asyncio.run(run())


def test_quota_stops_new_work_but_allows_monitoring(tmp_path, monkeypatch):
    store = seeded(tmp_path,monkeypatch,4)
    store.transition(4,"blocked",checkpoint="generation_intent",notebook_url="demo://notebook/4")
    class Page(DemoPage):
        async def submit_generation(self):
            if self.source.endswith("/2"):
                raise AccountBlocked("Video generation quota reached")
    class Browser:
        @asynccontextmanager
        async def job_page(self):
            yield Page()
    @asynccontextmanager
    async def session(settings):
        yield Browser()
    async def run():
        manager = BatchManager(store,session,live=False)
        manager.start(1,[1,2,3,4])
        await manager.task
        assert [j["status"] for j in store.jobs(1)] == ["completed","blocked","blocked","completed"]
        assert store.job(2)["checkpoint"] == "generation_intent"
        assert not store.job(3)["notebook_url"]
    asyncio.run(run())


def test_optional_media_probe(tmp_path,monkeypatch):
    import download_manager as media
    from types import SimpleNamespace
    path = tmp_path / "fixture.mp4"
    asyncio.run(DemoPage().download("fixture",path))
    monkeypatch.setattr(media.shutil,"which",lambda _: "ffprobe.exe")
    monkeypatch.setattr(media.subprocess,"run",lambda *a,**kw: SimpleNamespace(stdout=b'{"streams":[]}'))
    assert not media.has_video_stream(path)
    monkeypatch.setattr(media.subprocess,"run",lambda *a,**kw: SimpleNamespace(
        stdout=b'{"streams":[{"codec_type":"video","width":1280,"height":720}]}'))
    assert media.has_video_stream(path)
