import asyncio
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import Mock

import pytest

import config
import dashboard
import main
from demo_workflow import DemoBrowser, DemoPage, box, demo_session
from output_paths import checked_output_file, initialize_directories, project_output, resolve_output


def endpoint(app, path):
    return next(route.endpoint for route in app.routes if route.path == path)


def test_startup_initializes_and_recreates_directories_at_project_root(tmp_path, monkeypatch):
    root = tmp_path / "project"
    elsewhere = tmp_path / "elsewhere"
    root.mkdir()
    elsewhere.mkdir()
    monkeypatch.setattr(config, "ROOT", root)
    monkeypatch.chdir(elsewhere)
    monkeypatch.setattr(sys, "argv", ["main.py"])
    monkeypatch.setattr(main, "probe", lambda config: asyncio.sleep(0, result="ready"))
    assert main.main() == 0
    required = [root / name for name in ("output", "output/FBE", "logs", "data")]
    assert all(path.is_dir() for path in required)
    required[1].rmdir()
    app = dashboard.create_app(root / "data" / "test.db")

    async def start():
        async with app.router.lifespan_context(app):
            assert all(path.is_dir() for path in required)

    asyncio.run(start())
    initialize_directories()
    assert all(path.is_dir() for path in required)
    assert list(elsewhere.iterdir()) == []


@pytest.mark.parametrize("value", ["../outside", "output/../logs", "data/demo/output", "output/CON", "output/a:stream"])
def test_invalid_output_settings_are_rejected(tmp_path, monkeypatch, value):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    with pytest.raises(ValueError, match="under output"):
        resolve_output(value, live=True)


def test_file_at_output_directory_is_preserved(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    (tmp_path / "output").write_text("keep")
    with pytest.raises((ValueError, OSError)):
        initialize_directories()
    assert (tmp_path / "output").read_text() == "keep"


def test_reference_downloader_and_dashboard_share_project_output(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    database = tmp_path / "data" / "live.db"
    monkeypatch.setattr(main, "LIVE_DB", database)
    opener = Mock()
    monkeypatch.setattr(dashboard.os, "startfile", opener)
    app = dashboard.create_app(database, live=True)

    async def run():
        async with app.router.lifespan_context(app):
            store = app.state.store
            project = store.project(1)
            store.save_project(1, {**project, "output_dir": "output/Clients/FBE"})
            state = endpoint(app, "/api/state")
            assert not state()["downloads"]
            title = config.FBE_REFERENCE_VIDEO_TITLE
            path = main.reference_target(title)
            assert path.parent == tmp_path / "output/Clients/FBE"
            response = endpoint(app, "/api/projects/{project_id}/open-output")(1)
            assert response["path"] == str(path.parent)
            opener.assert_called_once_with(path.parent)
            path.write_bytes(box(b"ftyp", b"isom") + box(b"moov", b"mock") + box(b"mdat", b"mock"))
            main.record_download(title, path)
            entry, = state()["downloads"]
            assert entry["filename"] == "01-FBE-How Sales Funnels Book Local Service Clients.mp4"
            assert entry["file_size"] == path.stat().st_size
            assert entry["downloaded_at"]
            store.save_project(1, {**project, "output_dir": "output/Relocated"})
            assert main.reference_target(title) == path
            path.unlink()
            assert state()["downloads"] == []
            with pytest.raises(dashboard.HTTPException) as error:
                endpoint(app, "/api/downloads/{job_id}")(entry["id"])
            assert error.value.status_code == 404

    asyncio.run(run())


@pytest.mark.parametrize("size", [1, 3, 5, 10])
def test_demo_batches_use_project_output_and_publish_jobs_independently(tmp_path, monkeypatch, size):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    release = asyncio.Event()
    saved = asyncio.Event()

    class StaggeredPage(DemoPage):
        async def wait_video(self, generating, gate):
            if size > 1 and self.source.endswith("/2"):
                await release.wait()
            return await super().wait_video(generating, gate)

        async def download(self, title, target):
            await super().download(title, target)
            if self.source.endswith("/1"):
                saved.set()

    class StaggeredBrowser(DemoBrowser):
        @asynccontextmanager
        async def job_page(self):
            yield StaggeredPage()

    @asynccontextmanager
    async def session(settings):
        yield StaggeredBrowser()

    app = dashboard.create_app(tmp_path / "data" / "demo.db", session=session if size > 1 else demo_session)

    async def run():
        async with app.router.lifespan_context(app):
            store = app.state.store
            manager = app.state.manager
            store.save_settings({**store.settings(), "batch_size": size, "pacing_seconds": 0})
            project = store.project(1)
            store.save_project(1, {**project, "output_dir": "output/Custom"})
            store.import_records(1, [
                dict(record_id=str(n), sequence=f"{n:02}", blog_keyword="demo",
                     blog_url=f"https://example.com/{n}", prompt="  Demo prompt\n")
                for n in range(1, size + 1)
            ])
            manager.start(1, [job["id"] for job in store.jobs(1)])
            state = endpoint(app, "/api/state")
            if size > 1:
                await asyncio.wait_for(saved.wait(), 5)
                assert any(entry["sequence"] == "01" for entry in state()["downloads"])
                assert not manager.task.done()
                release.set()
            await asyncio.wait_for(manager.task, 5)
            assert len(state()["downloads"]) == size
            project = store.project(1)
            expected = project_output(project, store.settings(), live=False)
            for entry in state()["downloads"]:
                path = Path(entry["output_path"])
                assert path.parent == expected == tmp_path / "data/demo/output/Custom"
                with pytest.raises(ValueError):
                    checked_output_file(path, live=True)
            assert list((tmp_path / "output").rglob("*.mp4")) == []

    asyncio.run(run())
