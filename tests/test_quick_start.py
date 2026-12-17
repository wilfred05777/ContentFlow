import asyncio
import io
import json
import threading
import time
from contextlib import asynccontextmanager
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from openpyxl import Workbook

import config
from dashboard import create_app
from demo_workflow import DemoPage
from test_workspace import local_server

PROMPT = "  Keep punctuation!\nSecond line.  "
MANUAL_HEADER = 'Topic,Generation prompt,Notebook URL,Blog URL,Sequence,Artifact title\n'


def notebook(sequence):
    return f"https://notebook.google.com/notebook/00000000-0000-0000-0000-{sequence:012x}"


def upload_url(base, project, name, raw):
    return Request(base + f"/api/workspace/{project}/uploads", data=raw,
                   headers={"X-Filename": name, "X-ContentFlow": "dashboard"})


def request(base, path, data=None):
    body = json.dumps(data).encode() if data is not None else None
    with urlopen(Request(base + "/api/" + path, data=body, headers={
        "X-ContentFlow": "dashboard", "Content-Type": "application/json",
    }), timeout=5) as response:
        return json.load(response)


def workbook():
    book = Workbook()
    book.active.title = "Keywords and pages"
    book.active.append(["Keyword", "Landing page", "Document"])
    book.active.append(["Landing", "https://example.com", "https://example.org/document"])
    sheet = book.create_sheet("Reels FBE")
    sheet.append(["BLOG KEYWORD", "BLOG URL", None, "PROMPT erdo", "VIDEO LINK (edited)",
                  "Gemini Raw video Generating Links", "VIDEO LOCATION"])
    sheet.append(["First", "https://example.com/article-27 ", 27.0, PROMPT, None, notebook(27), None])
    sheet.append([None] * 7)
    sheet.append(["Second", "https://example.com/article-39", 39, "New prompt"])
    raw = io.BytesIO()
    book.save(raw)
    return raw.getvalue()


def test_quick_start_workbook_preview_and_source_routes(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    with local_server(create_app(tmp_path / "data/test.db")) as base:
        with urlopen(base, timeout=5) as response:
            html = response.read().decode()
        assert '<section id="quick"><h2>Video Automation</h2>' in html
        for title in ("Data Sources", "Data Explorer", "Workflow Builder", "AI Assistant", "Settings", "Logs"):
            assert title in html
        with urlopen(base + "/assets/records.js", timeout=5) as response:
            script = response.read().decode("utf-8-sig")
        assert 'node("summary", "Show prompt")' in script
        assert "Expected filename" in html

        project = request(base, "projects", {"name": "test", "prefix": "TF"})["id"]
        projects = request(base, "state")["projects"]
        assert {p["prefix"]: p["output_dir"] for p in projects} == {"FBE": "output/FBE", "TF": "output/TF"}
        with urlopen(upload_url(base, project, "Funnel.xlsx", workbook()), timeout=5) as response:
            source = json.load(response)["id"]
        path = f"workspace/{project}/"
        assert request(base, path + "sources")[0]["id"] == source
        assert request(base, "google/status")["state"] == "unavailable"
        with pytest.raises(HTTPError) as error:
            request(base, path + f"sources/{source}/")
        assert error.value.code == 404
        assert request(base, path + f"sources/{source}/1")["sheet"] == "Reels FBE"
        tabs = request(base, path + f"quick/source/{source}")
        wrong, correct = tabs["worksheets"]
        assert tabs["recommended"] == 1
        assert not wrong["fbe_compatible"] and "sequence" not in wrong["suggested"]
        assert correct["fbe_compatible"] and correct["start"] == 2
        assert correct["suggested"]["sequence"] == "C"

        params = dict(source_id=source, sheet=1, operation="queue_video", columns=correct["suggested"],
                      batch_size=3, concurrency=1, row_target="2-4", sequences="39, 027")
        preview = request(base, path + "quick/preview", params)
        assert [entry["row"] for entry in preview["included"]] == [2, 4]
        first = preview["included"][0]
        assert first["inputs"] == {"label": "First", "source_url": "https://example.com/article-27",
                                   "sequence": "27", "prompt": PROMPT, "notebook_url": notebook(27)}
        assert first["filename"] == "27-TF-{title}.mp4"
        assert preview["output_dir"].endswith(str(config.DEMO_OUTPUT_DIR / "TF"))
        missing = request(base, path + "quick/preview", {**params, "sequences": "39,99"})
        assert missing["missing_sequences"] == [99]
        with pytest.raises(HTTPError) as error:
            request(base, path + f'quick/{missing["id"]}/start', {"rows": [4]})
        assert error.value.code == 400
        with pytest.raises(HTTPError) as error:
            request(base, path + "quick/preview", {**params, "sheet": 0})
        assert error.value.code == 400


def test_live_quick_start_approval_and_reference_preservation(tmp_path, monkeypatch):
    from demo_workflow import box
    from job_store import JobStore

    monkeypatch.setattr(config, "ROOT", tmp_path)
    db = tmp_path / "data/test.db"
    store = JobStore(db)
    target = tmp_path / "output/FBE/01-FBE-Reference.mp4"
    target.parent.mkdir(parents=True)
    payload = box(b"ftyp", b"isom") + box(b"moov", b"mock") + box(b"mdat", b"mock")
    target.write_bytes(payload)
    store.record_reference_download(sequence="01", notebook_url=notebook(1), title="Reference", path=target)

    @asynccontextmanager
    async def forbidden_session(settings):
        pytest.fail("Browser must stay closed without an eligible approved batch")
        yield

    with local_server(create_app(db, live=True, session=forbidden_session)) as base:
        path = "workspace/1/"
        alias = notebook(1).replace("notebook.google.com", "notebooklm.google.com")
        data = f"Notebook URL,Topic\n{alias},Already downloaded\n{notebook(2)},New download\n"
        with urlopen(upload_url(base, 1, "Links.csv", data.encode()), timeout=5) as response:
            source = json.load(response)["id"]
        preview = request(base, path + "quick/preview", {
            "source_id": source, "sheet": 0, "operation": "queue_download",
            "columns": {"notebook_url": "A", "label": "B"}, "sequence_start": 1,
        })
        assert [(row["row"], row["inputs"]["sequence"]) for row in preview["included"]] == [(3, "02")]
        assert preview["skipped"][0]["findings"] == ["Already downloaded"]
        alias_preview = request(base, path + "quick/preview", {
            "source_id": source, "sheet": 0, "operation": "queue_download", "row_target": "2",
            "columns": {"notebook_url": "A"}, "sequence_start": 12,
        })
        assert not alias_preview["included"] and alias_preview["skipped"][0]["inputs"]["sequence"] == "12"
        route = path + f'quick/{preview["id"]}/start'
        with pytest.raises(HTTPError) as error:
            request(base, route, {"rows": [3]})
        assert error.value.code == 403
        with pytest.raises(HTTPError) as error:
            request(base, route, {"rows": [2], "live_approval": True})
        assert error.value.code == 400
        state = request(base, "state")
        assert [(job["id"], job["file_size"]) for job in state["downloads"]] == [(1, len(payload))]
        assert target.read_bytes() == payload


@pytest.mark.parametrize("mode,count,concurrency", [
    ("queue_video", 1, 1), ("queue_video", 3, 2), ("queue_video", 5, 3), ("queue_video", 3, 3), ("queue_video", 5, 5),
    ("queue_video", 10, 3), ("queue_video", 10, 10), ("queue_download", 10, 3),
])
def test_quick_start_batch_modes(tmp_path, monkeypatch, mode, count, concurrency):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    lock = threading.Lock()
    opened = peak = 0
    prepared, downloaded = [], []
    release_first = threading.Event()
    full = asyncio.Event()
    downloading = mode == "queue_download"

    class Page(DemoPage):
        async def open_existing(self, url):
            assert downloading
            self.url = url

        async def prepare_create(self):
            assert not downloading

        async def prepare_source(self, url):
            assert not downloading
            await super().prepare_source(url)

        async def prepare_short(self, prompt):
            assert not downloading
            prepared.append((self.source, prompt))

        async def wait_video(self, generating, gate):
            seq = int(self.url.rsplit("-", 1)[-1], 16) if downloading else int(self.source.rsplit("/", 1)[-1])
            await full.wait()
            if seq == 20 and count > 1:
                while not release_first.is_set():
                    await asyncio.sleep(.01)
            await gate.wait()
            return "Demo video"

        async def download(self, title, target):
            seq = int(target.name.split("-", 1)[0])
            expected = notebook(seq) if downloading else f"https://example.com/{seq}"
            assert (self.url if downloading else self.source) == expected
            await super().download(title, target)
            downloaded.append(seq)

    class Browser:
        @asynccontextmanager
        async def job_page(self):
            nonlocal opened, peak
            with lock:
                opened += 1
                peak = max(peak, opened)
                if peak == concurrency:
                    full.set()
            try:
                yield Page()
            finally:
                with lock:
                    opened -= 1

    @asynccontextmanager
    async def session(settings):
        assert settings["batch_size"] == count and settings["concurrency"] == concurrency
        yield Browser()

    app = create_app(tmp_path / "data/test.db", session=session)
    with local_server(app) as base:
        settings = request(base, "state")["settings"]
        app.state.store.save_settings({**settings, "pacing_seconds": 0})
        numbers = list(range(20, 20 + count))
        content = MANUAL_HEADER + "".join(f'Topic {n},"  Prompt {n}!  ",{notebook(n)},https://example.com/{n},{n},Demo video\n'
                                           for n in numbers)
        with urlopen(upload_url(base, 1, "Arbitrary.csv", content.encode()), timeout=5) as response:
            source = json.load(response)["id"]
        path = "workspace/1/"
        columns = {"sequence": "E", "label": "A"}
        columns.update({"notebook_url": "C", "title": "F"} if downloading else {"source_url": "D", "prompt": "B"})
        params = dict(source_id=source, sheet=0, operation=mode, columns=columns, batch_size=count,
                      concurrency=concurrency, filename_template="{sequence}-{prefix}-{title}.mp4")
        preview = request(base, path + "quick/preview", params)
        stale = request(base, path + "quick/preview", params)
        route = path + f'quick/{preview["id"]}/start'
        rows = [item["row"] for item in preview["included"]]
        result = request(base, route, {"rows": rows})
        try:
            if count > 1:
                deadline = time.monotonic() + 4
                while not downloaded and time.monotonic() < deadline:
                    time.sleep(.01)
                assert downloaded and 20 not in downloaded
        finally:
            release_first.set()
        deadline = time.monotonic() + 5
        while (state := request(base, "state"))["batch"]["status"] != "finished" and time.monotonic() < deadline:
            time.sleep(.025)
        assert peak == concurrency
        assert len(state["downloads"]) == count
        assert all(job["download_status"] == "validated" for job in state["downloads"])
        assert sorted(downloaded) == numbers
        expected_prompts = [] if downloading else [(f"https://example.com/{n}", f"  Prompt {n}!  ") for n in numbers]
        assert sorted(prepared) == sorted(expected_prompts)
        assert request(base, path + "quick/preset")["columns"] == columns
        assert request(base, route, {"rows": rows}) == result
        with pytest.raises(HTTPError) as error:
            request(base, path + f'quick/{stale["id"]}/start', {"rows": rows})
        assert error.value.code == 400
        retry = request(base, path + "quick/preview", params)
        assert len(retry["skipped"]) == count and not retry["included"]
