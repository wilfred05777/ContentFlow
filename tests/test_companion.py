"""Companion protocol with synthetic identities, no external browser session."""
import base64
import hashlib
import json
import os
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
import config
from companion import EXTENSION_ORIGIN
from dashboard import create_app
from test_record_manager import params, upload
from test_workspace import local_server


def test_companion_identity_and_permissions():
    manifest = json.loads(Path("chrome_extension/manifest.json").read_text())
    digest = hashlib.sha256(base64.b64decode(manifest["key"])).hexdigest()[:32]
    assert EXTENSION_ORIGIN == "chrome-extension://" + "".join(chr(97 + int(x, 16)) for x in digest)
    assert set(manifest["permissions"]) == {"identity", "identity.email", "storage", "scripting", "downloads"}
    assert set(manifest["host_permissions"]) == {"http://127.0.0.1/*", "https://notebook.google.com/*",
                                                 "https://notebooklm.google.com/*"}


def test_companion_sessions_and_execution_gate(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    app = create_app(tmp_path / "test.db", live=True)
    with local_server(app) as base:
        def post(path, body=None, session="", token="", origin=EXTENSION_ORIGIN, expected=200):
            report = path == "companion/report"
            headers = {"Host": "127.0.0.1:8765", "Content-Type": "application/json",
                       "Origin": origin if report else "http://127.0.0.1:8765",
                       "X-ContentFlow": "companion" if report else "dashboard"}
            if session:
                headers["X-Workspace"] = session
            if token:
                headers["Authorization"] = "Bearer " + token
            try:
                response = urlopen(Request(base + "/api/" + path, json.dumps(body or {}).encode(), headers), timeout=5)
            except HTTPError as error:
                response = error
            assert response.code == expected, response.read()
            return json.load(response)

        a, b = [post("companion/session")["session"] for _ in range(2)]
        def status(key):
            return post("companion/status", session=key)
        assert status(a)["state"] == "disconnected"
        observation = dict(session=a, instance="a"*32, state="homepage", email="One@example.com", notebook="one@example.com")
        report = "companion/report"
        post(report, observation, origin="https://example.com", expected=403)
        post(report, dict(observation, command="generate"), expected=422)
        token = post(report, observation)["token"]
        assert status(a)["state"] == "verified"
        post(report, observation, expected=403)
        post(report, dict(observation, instance="b"*32), token=token, expected=403)
        second = dict(observation, session=b, instance="b"*32, email="two@example.com")
        token_b = post(report, second)["token"]
        assert status(b)["state"] == "mismatch"
        post(report, second, token=token, expected=403)
        for state in ["sign_in", "capacity", "quota", "restricted", "closed"]:
            post(report, dict(second, state=state, notebook=""), token=token_b)
            assert status(b)["state"] == state
        post(report, dict(second, email=""), token=token_b)
        assert status(b)["state"] == "identity_unavailable"
        info = status(a)
        assert info["identity_verified"] and not info["verified"] and info["paired"]
        assert info["notebook"] == info["email"] == "one@example.com"
        assert not info["reported_adapter"] and info["expected_adapter"] == "notebook-v3"
        assert info["heartbeat"] and token not in json.dumps(info) and a not in json.dumps(info)
        source = upload(base, 2)
        plan = post("workspace/1/quick/preview", params(source), a)
        assert plan["browser_mode"] == "companion" and plan["verified_account"] == "one@example.com"
        assert not plan["verified"] and plan["notebook_profile"] is None
        for key in [a, b, ""]:
            post(f"workspace/1/quick/{plan['id']}/run", dict(rows=[2], live_approval=True), key, expected=403)
        for path in ["batches", "batches/resume", "notebook/open", "notebook/switch-account"]:
            post(path, session=a, expected=403)
        assert not app.state.store.jobs(1) and not app.state.notebook.busy()
        import companion
        from types import SimpleNamespace
        now = companion.time.monotonic()
        monkeypatch.setattr(companion, "time", SimpleNamespace(monotonic=lambda: now + 30))
        assert status(a)["state"] == "disconnected"
        monkeypatch.setattr(companion, "time", SimpleNamespace(monotonic=lambda: now + 601))
        post("companion/status", session=a, expected=410)
        post(report, observation, token=token, expected=403)


def test_chrome_workspace_default_no_fallback(tmp_path, monkeypatch):
    if os.environ.get("CONTENTFLOW_TEST_CHROME") != "1":
        pytest.skip("Enable isolated Chrome tests.")
    from playwright.sync_api import sync_playwright, expect
    monkeypatch.setattr(config, "ROOT", tmp_path)
    app = create_app(tmp_path / "companion.db", live=True)
    with local_server(app) as base, sync_playwright() as pw:
        upload(base, 2)
        browser = pw.chromium.launch_persistent_context(tmp_path / "dashboard", channel="chrome",
            chromium_sandbox=True, viewport={"width": 390, "height": 820}, timeout=15000)
        try:
            page = browser.pages[0]
            posts = []
            page.on("request", lambda req: posts.append(req.url) if req.method == "POST" else None)
            page.goto(base)
            expect(page.locator("#workspace-status")).to_contain_text("Companion missing")
            expect(page.locator("#notebook-switch")).to_be_hidden()
            page.locator("#quick-preview").click()
            page.locator("#record-cards input[data-row='2']").check()
            expect(page.locator("#quick-start")).to_be_disabled()
            assert not any("/notebook/" in url or "/google/connect" in url for url in posts)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        finally:
            browser.close()


def call(base, path, data, key="", token="", expected=200):
    report = path == "companion/report"
    headers = {"Host":"127.0.0.1:8765", "Content-Type":"application/json",
               "Origin":EXTENSION_ORIGIN if report else "http://127.0.0.1:8765",
               "X-ContentFlow":"companion" if report else "dashboard"}
    if key:
        headers["X-Workspace"] = key
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        response = urlopen(Request(base + "/api/" + path, json.dumps(data).encode(), headers),timeout=5)
    except HTTPError as error:
        response = error
    payload = json.load(response)
    assert response.code == expected, payload
    return payload


def paired(key):
    return dict(session=key, instance="d"*32, state="homepage", email="test@example.com",
                notebook="test@example.com", adapter="notebook-v3", extension_version="0.4.4")


@pytest.mark.parametrize("block", [False, True])
def test_workspace_execution_through_http(tmp_path, monkeypatch, block):
    import time
    import companion_execution
    from demo_workflow import DEMO_MP4
    from test_quick_start import request
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(companion_execution, "download_root", lambda: tmp_path / "Downloads")
    app = create_app(tmp_path / "execution.db", live=True)
    with local_server(app) as base:
        store = app.state.store
        store.save_settings({"pacing_seconds":0, "notebook_disconnected":True})
        source = upload(base, 2)
        key = call(base, "companion/session", {})["session"]
        obs = paired(key)
        token = call(base, "companion/report", obs)["token"]
        def report(**extra):
            return call(base, "companion/report", obs | extra, token=token)
        def preview():
            return call(base, "workspace/1/quick/preview", params(source), key)
        plan = preview()
        assert plan["verified"] and plan["verified_account"] == obs["email"]
        def run(plan, expected=200, session=key):
            return call(base, f"workspace/1/quick/{plan['id']}/run",
                        dict(rows=[2], live_approval=True, notebook_profile=plan["notebook_profile"]), session, expected=expected)
        report(notebook="other@example.com")
        run(plan,403)
        report()
        run(plan,403)
        plan = preview()
        run(plan,403,session="")
        other = call(base, "companion/session", {})["session"]
        call(base,"companion/report",paired(other))
        run(plan,403,session=other)
        assert not store.jobs(1)
        batch = run(plan)
        call(base,"batches/cancel",{},other,expected=403)
        operations = []
        reply = None
        deadline = time.monotonic()+12
        while time.monotonic() < deadline:
            result = report(reply=reply)
            reply = None
            if not result["active"]:
                break
            task = result["command"]
            if not task:
                time.sleep(.02)
                continue
            op = task["operation"]
            operations.append(op)
            assert task["email"] == obs["email"]
            reply = {"id":task["id"],"value":"ok"}
            if block and op == "check":
                reply = {"id":task["id"],"error":"capacity"}
            if op == "create":
                reply["value"] = "https://notebook.google.com/notebook/abc-123"
            if op in ("prepareSource","submitSource","verifySource"):
                assert task["args"]["source"] == "https://example.com/1"
                if op == "verifySource":
                    reply["value"] = "verified"
            if op == "hasVideo":
                reply["value"] = "no"
            if op in ("prepareShort","generate"):
                assert task["args"]["prompt"] == "Prompt about record 1"
                assert task["args"]["source"] == "https://example.com/1"
                assert task["args"]["language"] == "English" and not task["args"]["later"]
            if op == "video":
                if operations.count("video") == 1:
                    assert store.jobs(1)[0]["checkpoint"] == "generation_intent"
                    reply.update(value="", generating=True)
                else:
                    assert store.jobs(1)[0]["checkpoint"] == "generation_submitted"
                    reply["value"] = "Fixture title"
            if op == "download":
                name = task["args"]["name"]
                file = tmp_path / "Downloads" / "ContentFlow" / name
                file.parent.mkdir(parents=True)
                file.write_bytes(DEMO_MP4)
                reply["value"] = name
        job = store.jobs(1)[0]
        assert job["batch_id"] == batch["batch_id"]
        if block:
            assert job["status"] == "blocked" and "capacity" in job["error"]
            assert operations == ["home","check"]
            return
        assert job["status"] == "completed", (operations, job["error"])
        assert job["download_status"] == "validated" and job["file_size"] == file.stat().st_size
        assert Path(job["output_path"]).name == "01-FBE-Fixture title.mp4"
        assert operations.count("create") == operations.count("generate") == operations.count("download") == 1
        assert request(base,"state")["downloads"][0]["account"] == obs["email"]
        assert request(base,"workspace/1/production?status=completed")["rows"][0]["account"] == obs["email"]
        assert store.settings()["notebook_disconnected"]



def test_chrome_workspace_approval_and_notebook_controls(tmp_path, monkeypatch):
    """Run the real isolated-world operations in Chrome on intercepted HTML only."""
    if os.environ.get("CONTENTFLOW_TEST_CHROME") != "1":
        pytest.skip("Enable isolated Chrome tests.")
    from playwright.sync_api import sync_playwright, expect
    monkeypatch.setattr(config,"ROOT",tmp_path)
    app = create_app(tmp_path / "ui.db",live=True)
    with local_server(app) as base, sync_playwright() as pw:
        upload(base,2)
        browser = pw.chromium.launch_persistent_context(tmp_path / "dashboard",channel="chrome",
            chromium_sandbox=True,viewport={"width":390,"height":820},timeout=15000)
        try:
            page = browser.pages[0]
            page.set_default_timeout(9000)
            errors = []
            page.on("pageerror",lambda error: errors.append(str(error)))
            page.goto(base)
            panel = page.locator("#workspace-panel")
            page.locator("#workspace-panel[data-session]").wait_for()
            key = panel.get_attribute("data-session")
            obs = paired(key)
            page.locator("#quick-preview").click()
            page.locator("#record-cards input[data-row='2']").check()
            expect(page.locator("#quick-approval")).to_be_disabled()
            legacy = obs | {"adapter":"notebook-v1", "extension_version":"0.4.0"}
            token = call(base,"companion/report",legacy)["token"]
            panel.evaluate("el => el.dataset.bridge='connected'")
            expect(page.locator("#workspace-status")).to_contain_text("received notebook-v1")
            expect(page.locator("#approval-details")).to_contain_text("received notebook-v1")
            expect(page.locator("#current-account")).to_contain_text("execution blocked")
            expect(page.locator("#workspace-diagnostics")).to_contain_text("0.4.0")
            expect(page.locator("#quick-approval")).to_be_disabled()
            call(base,"companion/report",obs,token=token)
            expect(page.locator("#workspace-status")).to_contain_text("account verified")
            expect(page.locator("#workspace-diagnostics")).to_contain_text("0.4.4")
            expect(page.locator("#quick-approval")).to_be_enabled()
            expect(page.locator("#record-cards input[data-row='2']")).to_be_checked()
            page.locator("#quick-preview").click()
            page.locator("#record-cards input[data-row='2']").check()
            expect(page.locator("#quick-start")).to_be_disabled()
            page.locator("#quick-approval").check()
            expect(page.locator("#quick-start")).to_be_enabled()
            expect(page.locator("#quick-policy")).to_contain_text("Ready to start")
            page.locator("#workspace-reconnect").click()
            page.wait_for_function("key => {const s=document.querySelector('#workspace-panel').dataset.session; return s && s!==key}", arg=key)
            expect(page.locator("#quick-start")).to_be_disabled()
            expect(page.locator("#quick-approval")).not_to_be_checked()
            obs = paired(panel.get_attribute("data-session"))
            token = call(base,"companion/report",obs)["token"]
            panel.evaluate("el => el.dataset.bridge='connected'")
            expect(page.locator("#quick-approval")).to_be_enabled(timeout=9000)
            expect(page.locator("#record-cards input[data-row='2']")).to_be_checked()
            page.locator("#quick-approval").check()
            expect(page.locator("#quick-start")).to_be_enabled()
            call(base,"companion/report",obs | {"state":"quota"},token=token)
            expect(page.locator("#quick-start")).to_be_disabled()
            expect(page.locator("#quick-approval")).not_to_be_checked()
            assert not errors and not app.state.store.jobs(1)

            tab = browser.new_page()
            tab.set_default_timeout(7000)
            html = """<button aria-label="Google Account: Tester (test@example.com)">User</button>
            <button onclick="window.created=true">Create notebook</button>
            <aside aria-label="Sources"><input placeholder="Search the web for new sources" onkeydown="window.entered=event.key">
            <button onclick="window.opened=true">Web</button>
            <button aria-label="Search" onclick="window.submitted=true;document.querySelector('source-card').hidden=false">Go</button>
            <source-card hidden style="display:block"><input type="checkbox" checked><a href="https://example.com/1">Example</a></source-card></aside>
            <input aria-label="Notebook title" value="Fixture">
            <section aria-label="Studio"><button onclick="document.querySelector('dialog').showModal()">Customize Video Overview</button></section>
            <dialog aria-label="Video Overview"><label><input type="radio">Short</label>
            <textarea aria-label="Customized topic"></textarea>
            <button onclick="window.generated=true;this.parentElement.close()">Generate</button></dialog>"""
            tab.route("**/*",lambda route: route.fulfill(status=200,content_type="text/html",body=html))
            tab.goto("https://notebook.google.com/")
            script = Path("chrome_extension/notebook.js").read_text(encoding="utf-8-sig")
            tab.evaluate(script + "\nwindow.step=notebookStep; void 0;")
            def step(op, **args):
                return tab.evaluate("([operation,args]) => window.step({operation,args,email:'test@example.com',deadline:Date.now()+6000})",
                                    [op,dict(url=tab.url, **args)])
            assert step("create") == {"value":"ok"} and tab.evaluate("window.created")
            tab.evaluate("history.pushState(null,'','/notebook/abc-123')")
            source = "https://example.com/1"
            for action in ("prepareSource","submitSource","verifySource"):
                assert "error" not in step(action,source=source)
            assert tab.evaluate("window.submitted && !window.opened && !window.entered")
            assert step("hasVideo") == {"value":"no"}
            assert step("rename",prefix="01-FBE") == {"value":"ok"}
            prompt = "  Keep spacing.\nSecond line!  "
            assert step("prepareShort",prompt=prompt,source=source) == {"value":"ok"}
            assert step("generateLater",prompt=prompt,source=source)["error"] == "generateLater"
            assert not tab.evaluate("Boolean(window.generated)")
            assert step("generate",prompt=prompt,source=source) == {"value":"ok"} and tab.evaluate("window.generated")
            tab.evaluate("""document.body.insertAdjacentHTML('beforeend',`
                <artifact-library-item style="display:block"><span>Video Overview</span>
                <h3>Mock title</h3><button>Play</button>
                <button aria-label="More options" aria-controls="actions" onclick="document.getElementById('actions').hidden=false">...</button>
                </artifact-library-item><div role="menu" id="actions" hidden>
                <button role="menuitem" onclick="window.wrong=true">Delete</button>
                <button role="menuitem" onclick="window.downloaded=true">Download</button>
                <button role="menuitem">Rename</button></div>`)""")
            assert step("video") == {"value":"Mock title"}
            assert step("download",title="Mock title") == {"value":"ok"}
            assert tab.evaluate("window.downloaded && !window.wrong")
        finally:
            browser.close()
