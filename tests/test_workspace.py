import asyncio
import io
import json
import socket
import threading
import time
from contextlib import contextmanager
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import ZipFile

import pytest
import uvicorn
from openpyxl import Workbook
from pydantic import ValidationError

import config
import sheets_source
from dashboard import create_app
from datasets import bounds, read_upload, selected_cells
from workflows import Workflow, execution_preview, suggest


def video_definition(source=1):
    return dict(name="Client video", source_id=source, sheet=0, header=1, start=2, target="A2:C2, E3:E3",
                fields=[
                    {"id": "sequence", "name": "Number", "type": "column", "source": "A"},
                    {"id": "article", "name": "Article Address", "type": "column", "source": "B"},
                    {"id": "prompt", "name": "Video Instruction", "type": "column", "source": "C"},
                    {"id": "shared", "name": "Shared Direction", "type": "cell", "source": "E3"},
                    {"id": "combined", "name": "Combined", "type": "template", "source": "{shared}|{prompt}"},
                    {"id": "disabled", "name": "Hidden", "type": "cell", "source": "ZZZ99", "enabled": False},
                ],
                actions=[{"action": "audit"}, {"action": "queue_video"}],
                bindings={"sequence": "sequence", "source_url": "article", "prompt": "prompt"},
                conditions=[{"field": "D", "operator": "equals", "value": "Approved"}], batch_size=3, concurrency=2)


CSV = b'Number,Address,Instruction,Status,Notes\r\n27,https://example.com/item,"  Line one\r\nLine two  ",Approved,\r\n28,https://example.com/other,Other,Draft,Shared instruction\r\n'


def test_csv_tsv_and_coordinates():
    csv_sheet, = read_upload(".csv", CSV)
    assert csv_sheet["rows"][1][2] == "  Line one\r\nLine two  "
    tab, = read_upload(".tsv", "A\tB\n1\t two  \n\n".encode("utf-16"))
    assert tab["rows"][1] == ["1", " two  "]
    assert tab["summary"]["blank_rows"] == 1
    headerless, = read_upload(".csv", b"27,https://example.com\n")
    assert headerless["header"] == 0
    with pytest.raises(ValueError, match="malformed"):
        read_upload(".csv", b'a,b\n"x,y\n')
    assert selected_cells(bounds("Rows 2–3, Cell E3, Columns A and B", 3, 5)) == (
        {(r, c) for r in (2, 3) for c in range(1, 6)} | {(1, 1), (1, 2)}
    )


def test_xlsx_worksheets_hyperlinks_and_formula_cache():
    book = Workbook()
    book.active.title = "Article data"
    book.active["B2"] = "Article"
    book.active["B2"].hyperlink = "https://example.com"
    book.active["C5"] = "=SUM(1,2)"
    book.create_sheet("Notes")["J2"] = "  instructions  "
    data = io.BytesIO()
    book.save(data)
    first, second = read_upload(".xlsx", data.getvalue())
    assert first["name"] == "Article data"
    assert first["details"]["B2"]["hyperlink"] == "https://example.com"
    assert first["details"]["C5"] == {"formula": "=SUM(1,2)", "missing_cache": True}
    assert first["rows"][4][2] is None
    assert second["rows"][1][9] == "  instructions  "
    bad = io.BytesIO()
    with ZipFile(bad, "w") as archive:
        archive.writestr("xl/vbaProject.bin", b"test")
    with pytest.raises(ValueError, match="Unsafe"):
        read_upload(".xlsx", bad.getvalue())


def test_workflow_required_inputs_and_exact_preview():
    sheet, = read_upload(".csv", CSV)
    project = dict(name="Testing", prefix="QA", output_dir="")
    data = video_definition()
    plan = execution_preview(Workflow(**data), sheet, project)
    assert plan["selection"] == {"rows": 2, "columns": 4, "cells": 4}
    assert plan["excluded"] == 1
    only, = plan["included"]
    assert only["inputs"] == {"sequence": "27", "source_url": "https://example.com/item",
                              "prompt": "  Line one\r\nLine two  "}
    assert only["values"]["combined"] == "Shared instruction|  Line one\r\nLine two  "
    assert plan["references"]["shared"] == "E3"
    with pytest.raises(ValueError, match="Bind"):
        execution_preview(Workflow(**(data | {"bindings": {}})), sheet, project)
    with pytest.raises(ValidationError):
        Workflow(**(data | {"actions": [{"action": "shell"}]}))
    audit = Workflow(**(data | {"actions": [{"action": "audit"}], "bindings": {}, "fields": [],
                               "conditions": []}))
    assert len(execution_preview(audit, sheet, project)["included"]) == 2
    assert suggest("Use column B as the article URL. Process rows 10–20 and generate Short videos.")["target"] == "10:20"
    assert suggest("Use column B as the prompt and column C as the prompt.")["ambiguities"] == ["prompt"]


def test_google_adapter_is_bounded_and_read_only(monkeypatch):
    url = "https://docs.google.com/spreadsheets/d/test-id/edit?usp=sharing#gid=7"
    assert sheets_source.spreadsheet_identity(url) == ("test-id", 7)
    with pytest.raises(ValueError, match="sharing URL"):
        sheets_source.spreadsheet_identity("https://docs.google.com.evil/spreadsheets/d/x")
    monkeypatch.delenv("CONTENTFLOW_SHEETS_ACCESS_TOKEN", raising=False)
    with pytest.raises(ValueError, match="OAuth"):
        sheets_source.discover(url)
    requests = []

    def google(request, timeout):
        requests.append(request)
        if "/values/" in request.full_url:
            return io.BytesIO(b'{"values":[["Heading"],["  value  "]]}')
        return io.BytesIO(b'{"properties":{"title":"Example"},"sheets":[{"properties":{"sheetId":7,"title":"Client data","sheetType":"GRID","gridProperties":{"rowCount":100,"columnCount":26}}}]}')

    monkeypatch.setenv("CONTENTFLOW_SHEETS_ACCESS_TOKEN", "test-token")
    monkeypatch.setattr(sheets_source, "urlopen", google)
    assert sheets_source.discover(url)[1] == 7
    name, sheet = sheets_source.fetch_worksheet(url, 7)
    assert name == "Example" and sheet["rows"][1][0] == "  value  "
    assert all(r.get_method() == "GET" for r in requests)


def test_persisted_plan_queue_and_download(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    app = create_app(tmp_path / "data/test.db")
    route = lambda path: next(r.endpoint for r in app.routes if r.path == "/api/workspace/" + path)

    async def run():
        async with app.router.lifespan_context(app):
            store = app.state.store
            store.save_settings({**store.settings(), "pacing_seconds": 0})
            with store.transaction() as db:
                db.execute("INSERT INTO data_sources(project_id,name,kind,fingerprint,sheets) VALUES(1,?,?,?,?)",
                           ("test.csv", "csv", "fixture", json.dumps(read_upload(".csv", CSV))))
            data = Workflow(**video_definition(), output_dir="output/QA", filename_template="{sequence} {title}.mp4")
            created = route("{project_id}/workflow")(1, data)
            preview = route("{project_id}/plan")(1, data, **created)
            assert preview["version"] == 1
            route("{project_id}/workflow")(1, data.model_copy(update={"name": "Changed"}), created["workflow"])
            assert route("{project_id}/plan/{plan_id}/approve")(1, preview["id"]) == {"inserted": 1, "duplicates": 0}
            job, = store.jobs(1)
            assert job["prompt"] == "  Line one\r\nLine two  "
            with pytest.raises(ValueError, match="this project"):
                route("{project_id}/sources/{source_id}/{index}")(2, 1, 0)
            manager = app.state.manager
            manager.start(1, [job["id"]])
            await asyncio.wait_for(manager.task, 10)
            result = store.job(job["id"])
            assert result["status"] == "completed", result
            assert result["output_path"].endswith("27 Demo video.mp4")
            state = next(r.endpoint for r in app.routes if r.path == "/api/state")()
            assert not state["live"] and state["downloads"][0]["id"] == job["id"]
            assert state["jobs"][0]["provenance"]["workflow"] == "Client video"
            again = route("{project_id}/plan")(1, data)
            assert route("{project_id}/plan/{plan_id}/approve")(1, again["id"])["duplicates"] == 1
        async with app.router.lifespan_context(app):
            assert len(route("{project_id}/workflows")(1)) == 1
            assert app.state.store.jobs(1)[0]["status"] == "completed"

    asyncio.run(run())


@contextmanager
def local_server(app):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        url = "http://127.0.0.1:" + str(listener.getsockname()[1])
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(.02)
            assert server.started
            yield url
        finally:
            server.should_exit = True
            thread.join(5)


def test_upload_endpoints_require_local_dashboard_headers(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    with local_server(create_app(tmp_path / "data/test.db")) as url:
        upload = url + "/api/workspace/1/uploads"
        for headers in ({}, {"X-ContentFlow": "dashboard", "Origin": "https://example.com"}):
            with pytest.raises(HTTPError) as failure:
                urlopen(Request(upload, data=CSV, headers=headers), timeout=5)
            assert failure.value.code == 403
        headers = {"X-ContentFlow": "dashboard", "X-Filename": "Example.csv"}
        for duplicate in (False, True):
            with urlopen(Request(upload, data=CSV, headers=headers), timeout=5) as response:
                assert json.load(response)["duplicate"] is duplicate
        with pytest.raises(HTTPError) as failure:
            urlopen(Request(upload, data=b"x" * 5000001, headers=headers), timeout=5)
        assert failure.value.code == 400


def test_secure_chrome_dashboard_workflow(tmp_path, monkeypatch):
    import os
    from pathlib import Path
    if os.environ.get("CONTENTFLOW_TEST_CHROME") != "1":
        pytest.skip("Set CONTENTFLOW_TEST_CHROME=1 to test installed Chrome with sandboxing.")
    from playwright.sync_api import sync_playwright, expect

    monkeypatch.setattr(config, "ROOT", tmp_path)
    app = create_app(tmp_path / "data/test.db")
    with local_server(app) as url, sync_playwright() as playwright:
        app.state.store.save_settings({"pacing_seconds": 0})
        browser = playwright.chromium.launch_persistent_context(tmp_path / "chrome", channel="chrome",
                                                               chromium_sandbox=True, timeout=12000,
                                                               args=["--disable-gpu", "--disable-software-rasterizer"],
                                                               viewport={"width": 1100, "height": 800})
        try:
            page = browser.pages[0]
            page.set_default_timeout(8000)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("dialog", lambda dialog: dialog.accept())
            page.goto(url)
            screenshots = os.environ.get("CONTENTFLOW_SCREENSHOTS")

            def assert_no_overflow():
                overflowing = page.evaluate("""() => {
                    if (document.documentElement.scrollWidth <= innerWidth) return [];
                    return [...document.querySelectorAll('body *')].flatMap(element => {
                        if (!element.getClientRects().length) return [];
                        const edge = Math.ceil(element.getBoundingClientRect().right);
                        const overflow = element.scrollWidth - element.clientWidth;
                        return edge > innerWidth || overflow > 1
                            ? [[element.tagName, element.id, edge, overflow]] : [];
                    }).slice(0, 12);
                }""")
                assert not overflowing, (page.viewport_size, overflowing)
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

            def capture(name, selector=None):
                if screenshots:
                    destination = Path(screenshots)
                    destination.mkdir(parents=True, exist_ok=True)
                    path = destination / (name + ".png")
                    if selector:
                        page.locator(selector).screenshot(path=path, style="aside { position: static !important; }")
                    else:
                        page.evaluate("window.scrollTo(0, 0)")
                        page.screenshot(path=path, full_page=True)

            expect(page.get_by_role("heading", name="Video Automation")).to_be_visible()
            page.set_viewport_size({"width": 1440, "height": 900})
            capture("desktop-quick-start")
            page.get_by_text("Optional Google Sheets settings", exact=True).click()
            google = page.locator("#quick-google")
            expect(google.get_by_role("button", name="Continue with Google")).to_be_enabled()
            google.get_by_role("button", name="Continue with Google").click()
            expect(google.locator('[data-google="live-help"]')).to_be_visible()
            expect(google.locator('[data-google="live-help"]')).to_contain_text("--live --open")
            expect(google.get_by_role("button", name="Validate and discover worksheets")).to_be_disabled()
            expect(google.get_by_role("button", name="Disconnect Sheets")).to_be_disabled()
            page.locator("#quick-file").set_input_files({"name": "Sheets.csv", "mimeType": "text/csv", "buffer": CSV})
            page.get_by_text("Upload a spreadsheet", exact=True).click()
            page.get_by_role("button", name="Upload and select").click()
            expect(page.locator("#quick-sheet")).to_have_value("0")
            page.locator("#quick-mappings select[name=source_url]").select_option("B")
            page.locator("#record-scope").select_option("rows")
            expect(page.locator("#record-scope-value")).to_have_accessible_name("Physical rows, e.g. 2–11 or 2, 4, 9")
            page.locator("#record-scope-value").fill("2–3")
            expect(page.locator("#quick-target-value")).to_have_value("2–3")
            page.get_by_role("button", name="Preview records").click()
            expect(page.locator("#quick-rows")).to_contain_text("27")
            page.get_by_text("Show prompt", exact=True).first.click()
            expect(page.locator("#quick-rows")).to_contain_text("Line two")
            page.get_by_role("checkbox", name="Select physical row 2").check()
            capture("desktop-record-manager", "#record-manager")
            for width in (320, 360, 375, 390, 412, 480, 768, 1024, 1280, 1440, 1920):
                page.set_viewport_size({"width": width, "height": 850})
                assert_no_overflow()
                expect(page.get_by_role("checkbox", name="Select physical row 2")).to_be_checked()
            page.set_viewport_size({"width": 412, "height": 850})
            capture("mobile-quick-start")
            page.get_by_role("button", name="Menu").click()
            expect(page.get_by_role("navigation", name="Dashboard")).to_be_visible()
            capture("mobile-navigation")
            page.keyboard.press("Escape")
            expect(page.get_by_role("navigation", name="Dashboard")).to_be_hidden()
            page.locator("#record-cards").get_by_text("Record details").first.click()
            expect(page.locator("#record-cards").get_by_text("Line two", exact=False).first).to_be_visible()
            assert page.locator("#record-cards .record-toggle").first.bounding_box()["height"] >= 44
            capture("mobile-record-cards", "#record-manager")
            page.set_viewport_size({"width": 740, "height": 360})
            assert_no_overflow()
            expect(page.get_by_role("checkbox", name="Select physical row 2")).to_be_checked()
            page.set_viewport_size({"width": 1280, "height": 850})
            page.route("**/quick/*/run", lambda route: route.fulfill(
                status=409, json={"detail": "This sequence is already registered for this project. Refresh records."}),
                times=1)
            page.get_by_role("button", name="Start Batch", exact=True).click()
            expect(page.locator("#quick-start-error")).to_contain_text("already registered for this project")
            expect(page.get_by_role("checkbox", name="Select physical row 2", exact=True)).to_be_checked()
            page.get_by_role("button", name="Refresh records and review jobs").click()
            expect(page.locator("#quick-start-error")).to_be_hidden()
            expect(page.get_by_role("checkbox", name="Select physical row 2", exact=True)).to_be_checked()
            page.get_by_role("button", name="Start Batch", exact=True).click()
            expect(page.locator("#job-rows")).to_contain_text("Completed")
            page.set_viewport_size({"width": 360, "height": 800})
            expect(page.locator("#job-cards")).to_contain_text("Completed")
            assert_no_overflow()
            capture("mobile-jobs")
            page.get_by_role("button", name="Menu").click()
            page.get_by_role("button", name="Downloads", exact=True).click()
            expect(page.locator("#download-cards")).to_contain_text("Validated")
            assert_no_overflow()
            capture("mobile-downloads")
            page.get_by_role("button", name="Menu").click()
            page.get_by_role("button", name="Production", exact=True).click()
            expect(page.locator("#prod-rows")).to_contain_text("Completed")
            expect(page.locator("#prod-activity")).to_contain_text("1 downloads")
            page.locator("#prod-status").select_option("completed")
            expect(page.locator("#prod-note")).to_contain_text("1 of 1 completed")
            for width in (320, 360, 375, 390, 412, 480, 768, 1024, 1280, 1440, 1920):
                page.set_viewport_size({"width": width, "height": 800})
                assert_no_overflow()
            page.set_viewport_size({"width": 1280, "height": 850})
            page.get_by_role("button", name="Quick Start", exact=True).click()
            page.get_by_role("button", name="Preview records").click()
            registered = page.get_by_role("checkbox", name="Select physical row 2", exact=True)
            expect(registered).to_be_disabled()
            expect(registered).to_have_attribute("aria-description", "Already downloaded")
            page.get_by_role("button", name="Review job", exact=True).click()
            review = page.get_by_role("dialog", name="Review job 1 · Sequence 27")
            expect(review.get_by_role("link", name="Download file")).to_be_visible()
            page.keyboard.press("Escape")
            expect(review).to_be_hidden()
            page.get_by_role("button", name="Projects", exact=True).click()
            expect(page.get_by_role("heading", name="Projects", exact=True)).to_be_visible()
            page.get_by_text("Advanced Tools", exact=True).click()
            page.get_by_role("button", name="Data Sources", exact=True).click()
            page.locator("#upload-files").set_input_files([
                {"name": "Sheets.csv", "mimeType": "text/csv", "buffer": CSV},
                {"name": "Supplement.tsv", "mimeType": "text/tsv", "buffer": b"Name\tAmount\nTest\t30"},
            ])
            page.get_by_role("button", name="Upload files").click()
            expect(page.locator("#source-rows")).to_contain_text("Supplement.tsv")
            page.locator("#source-rows tr").filter(has_text="Sheets.csv").get_by_role("button", name="Explore").click()
            expect(page.locator("#explore-status")).to_contain_text("15 selected cells")
            page.locator("#explore-target").fill("A2:C2,E3")
            page.get_by_role("button", name="Apply selection").click()
            expect(page.locator("#explore-status")).to_contain_text("4 selected cells")
            page.get_by_role("button", name="Use in Workflow Builder").click()
            expect(page.locator("[name=target]")).to_have_value("A2:C2,E3")
            page.locator("#starter-template").select_option(label="Spreadsheet Data Audit")
            page.get_by_role("button", name="Use template").click()
            page.get_by_role("button", name="Save version").click()
            expect(page.locator("#notice")).to_have_text("Saved workflow version 1.")
            page.get_by_role("button", name="Preview and validate").click()
            expect(page.locator("#plan-summary")).to_contain_text("2 included")
            page.get_by_role("button", name="Approve local plan").click()
            expect(page.locator("#notice")).to_have_text("2 rows audited.")
            expect(page.get_by_text("Export approved report")).to_be_visible()
            page.get_by_role("button", name="Quick Start", exact=True).click()
            large = b"Topic,Blog URL,Sequence,Prompt\n" + b"".join(
                f"Example {n},https://example.com/{n}/{('long' * 80)},{n},Prompt {n}\n".encode() for n in range(100, 136))
            page.locator("#quick-file").set_input_files({"name": "Large.csv", "mimeType": "text/csv", "buffer": large})
            page.get_by_role("button", name="Upload and select").click()
            expect(page.locator("#quick-source").locator("option:checked")).to_have_text("Large.csv")
            page.get_by_role("button", name="Preview records").click()
            page.get_by_label("Rows per page").select_option("10")
            expect(page.locator("#record-page-total")).to_have_text("of 4")
            page.get_by_role("checkbox", name="Select physical row 2", exact=True).check()
            page.get_by_role("button", name="Next", exact=True).click()
            page.get_by_role("checkbox", name="Select physical row 12", exact=True).check()
            page.get_by_role("button", name="Previous", exact=True).click()
            expect(page.get_by_role("checkbox", name="Select physical row 2", exact=True)).to_be_checked()
            expect(page.locator("#record-execution")).to_contain_text("2 batches")
            page.get_by_role("button", name="Select all eligible in scope").click()
            expect(page.locator("#record-execution")).to_contain_text("36 batches")
            page.set_viewport_size({"width": 320, "height": 740})
            page.locator("#record-cards").get_by_text("Record details").first.click()
            assert_no_overflow()
            page.locator("#record-cards").get_by_role("button", name="Edit").first.click()
            dialog = page.get_by_role("dialog", name="Edit row 2")
            dialog.get_by_label("Source URL").fill("invalid")
            dialog.get_by_role("button", name="Save local edits").click()
            first_card = page.locator("#record-cards article").first
            expect(first_card.get_by_role("checkbox")).to_be_disabled()
            expect(first_card.get_by_role("checkbox")).to_have_attribute(
                "aria-description", "Blog URL must be an HTTP or HTTPS address.")
            first_card.get_by_role("button", name="Edit").click()
            dialog.get_by_role("button", name="Reset to source values").click()
            expect(first_card.get_by_role("checkbox")).to_be_enabled()
            page.set_viewport_size({"width": 1280, "height": 850})
            expect(page.locator("#quick-output")).to_have_value("output/FBE")
            expect(page.locator("#quick-output")).to_have_attribute("readonly", "")
            page.locator("#quick-create").click()
            page.locator("#quick-project-form input[name=name]").fill("Bendigo fixture")
            page.locator("#quick-project-form input[name=prefix]").fill("TJMB")
            page.locator("#quick-project-form button").click()
            expect(page.locator("#quick-output")).to_have_value("output/TJMB")
            expect(page.locator("#quick-source")).to_have_value("")
            expect(page.locator("#quick-start")).to_be_disabled()
            page.reload()
            expect(page.locator("#project")).to_have_value("2")
            expect(page.locator("#quick-output")).to_have_value("output/TJMB")
            page.locator("#project").select_option("1")
            expect(page.locator("#quick-output")).to_have_value("output/FBE")
            expect(page.locator("#quick-source option:checked")).to_have_text("Sheets.csv")
            expect(page.locator("#quick-start")).to_be_disabled()
            assert errors == []
        finally:
            browser.close()


def test_download_plan_reuses_batch_without_generation(tmp_path, monkeypatch):
    from contextlib import asynccontextmanager
    from demo_workflow import DemoPage
    from config import FBE_REFERENCE_URL

    monkeypatch.setattr(config, "ROOT", tmp_path)
    seen = []

    class ExistingPage(DemoPage):
        async def open_existing(self, url):
            seen.append(("open", url))

        async def prepare_create(self):
            pytest.fail("Existing downloads must not create notebooks")

        async def prepare_source(self, url):
            pytest.fail("Existing downloads must not import sources")

        async def prepare_short(self, prompt):
            pytest.fail("Existing downloads must not generate videos")

        async def download(self, title, target):
            seen.append(("download", title))
            await super().download(title, target)

    class Session:
        @asynccontextmanager
        async def job_page(self):
            yield ExistingPage()

    @asynccontextmanager
    async def session(settings):
        yield Session()

    app = create_app(tmp_path / "data/test.db", session=session)
    route = lambda path: next(r.endpoint for r in app.routes if r.path == "/api/workspace/" + path)

    async def run():
        async with app.router.lifespan_context(app):
            store = app.state.store
            sheets = read_upload(".csv", f"Sequence,Notebook\n45,{FBE_REFERENCE_URL}\n".encode())
            with store.transaction() as db:
                db.execute("INSERT INTO data_sources(project_id,name,kind,fingerprint,sheets) VALUES(1,?,?,?,?)",
                           ("existing.csv", "csv", "test-existing", json.dumps(sheets)))
            workflow = Workflow(name="Existing video", source_id=1, sheet=0, header=1, start=2,
                                fields=[dict(id="seq", name="Sequence", type="column", source="A"),
                                        dict(id="nb", name="Notebook", type="column", source="B")],
                                bindings={"sequence": "seq", "notebook_url": "nb"},
                                actions=[{"action": "queue_download"}])
            preview = route("{project_id}/plan")(1, workflow)
            route("{project_id}/plan/{plan_id}/approve")(1, preview["id"])
            job, = store.jobs(1)
            assert job["notebook_url"] == FBE_REFERENCE_URL
            manager = app.state.manager
            manager.start(1, [job["id"]])
            await asyncio.wait_for(manager.task, 5)
            assert store.job(job["id"])["status"] == "completed"
            assert seen == [("open", FBE_REFERENCE_URL), ("download", "Demo video")]

    asyncio.run(run())
