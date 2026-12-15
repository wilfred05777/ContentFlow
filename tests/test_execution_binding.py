"""v0.3.4 regression tests. All identities, profiles and browser operations are synthetic."""
import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest

import config
import notebook_workflow
from batch_manager import AccountBlocked
from dashboard import create_app
from demo_workflow import demo_session
from execution_binding import binding, record_check
from job_store import JobStore
from notebook_workflow import NotebookPage, notebook_context
from test_live_batch_registration import wait_for_batch
from test_quick_start import request, upload_url
from test_record_manager import params, upload
from test_workspace import local_server


def verified(store, key, email):
    config.BrowserConfig().profile_path(key).mkdir(parents=True, exist_ok=True)
    return record_check(store, key, "ready", email)


def rejected(base, route, body, reason):
    with pytest.raises(HTTPError) as error:
        request(base, route, body)
    assert error.value.code == 400
    assert reason in error.value.read().decode()


def test_both_profiles_pinned_and_approval_survives_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    db = tmp_path / "live.db"
    opened = []

    @asynccontextmanager
    async def session(settings):
        opened.append((settings["notebook_profile"], settings["verified_account"]))
        async with demo_session(settings) as browser:
            yield browser

    app = create_app(db, live=True, session=session)
    with local_server(app) as base:
        store = app.state.store
        store.save_settings({"pacing_seconds": 0})
        # A provider-side Sheets denial may never redirect to our callback.
        monkeypatch.setattr(app.state.google, "authorization_in_progress", lambda: True)
        source = upload(base, 3)
        ids = [request(base, "notebook/profiles", {"name": label})["id"] for label in ("A", "B")]
        for row, key, email in zip([2, 3], ids, ["a@example.com", "b@example.com"]):
            request(base, f"notebook/profiles/{key}/select", {})
            verified(store, key, email)
            plan = request(base, "workspace/1/quick/preview", params(source))
            assert plan["verified_account"] == email
            assert plan["project_id"] == 1 and plan["verification_status"] == "ready"
            result = request(base, f"workspace/1/quick/{plan['id']}/run",
                             dict(rows=[row], notebook_profile=key, live_approval=True))
            wait_for_batch(store, result["batch_id"])
            approved = json.loads(store.rows("SELECT snapshot FROM execution_plans WHERE id=?", (plan["id"],))[0]["snapshot"])
            assert approved["selected_record_ids"] == [approved["included"][0]["uid"]]
            assert approved["approved_at"] and approved["notebook_profile"] == key
            assert approved["verified_account"] == email
        assert opened == [(ids[0], "a@example.com"), (ids[1], "b@example.com")]
    with local_server(create_app(db, live=True, session=session)) as base:
        status = request(base, "notebook/status")
        assert status["selected"] == ids[1] and status["verified_account"] == "b@example.com"
        rows = request(base, "workspace/1/production?status=completed")["rows"]
        assert {r["profile"] for r in rows} == set(ids)
        assert len(request(base, "state")["downloads"]) == 2


def test_unverified_missing_changed_or_disconnected_never_starts(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    app = create_app(tmp_path / "live.db", live=True)
    with local_server(app) as base:
        store = app.state.store
        key = request(base, "notebook/profiles", {"name": "Label only"})["id"]
        request(base, f"notebook/profiles/{key}/select", {})
        source = upload(base, 2)
        def preview():
            plan = request(base, "workspace/1/quick/preview", params(source))
            return f"workspace/1/quick/{plan['id']}/run"
        approval = dict(rows=[2], live_approval=True, notebook_profile=key)
        rejected(base, preview(), approval, "untested")
        record_check(store, key, "ready", "first@example.com")
        rejected(base, preview(), approval, "unavailable")
        verified(store, key, "first@example.com")
        other = request(base, "projects", dict(name="Other", prefix="OTHER"))["id"]
        stale = preview()
        request(base, f"projects/{other}/select", {})
        request(base, "projects/1/select", {})
        rejected(base, stale, approval, "Project, account selection")
        assert binding(store.settings())["verified"]
        old = preview()
        request(base, "notebook/profiles/contentflow/select", {})
        request(base, f"notebook/profiles/{key}/select", {})
        rejected(base, old, approval, "verification changed")
        rejected(base, preview(), dict(rows=[2], live_approval=True), "profile changed")
        verified(store, key, "second@example.com")
        assert binding(store.settings())["verified_account"] == "first@example.com"
        rejected(base, preview(), approval, "mismatch")
        verified(store, key, "first@example.com")
        old = preview()
        request(base, "notebook/disconnect", {})
        rejected(base, old, approval, "disconnected")
        assert not store.jobs(1) and app.state.manager.task is None


def test_cross_project_upload_output_and_saved_plan_guards(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    app = create_app(tmp_path / "live.db", live=True, session=demo_session)
    with local_server(app) as base:
        store = app.state.store
        verified(store, "contentflow", "a@example.com")
        p = request(base, "projects", dict(name="Project Two", prefix="TJMB"))["id"]
        file = b"Topic,Blog URL,Sequence,Prompt\nExample,https://example.com,28,Exact\n"
        def add(project):
            with urlopen(upload_url(base, project, "same.csv", file)) as response:
                return json.load(response)["id"]
        src = add(1)
        other = add(p)
        route = "workspace/1/quick/preview"
        rejected(base, route, params(other), "project")
        rejected(base, route, params(src, output_dir="output/TJMB"), "Output")
        rejected(base, route, params(src, filename_template="{sequence}-TJMB-{title}.mp4"), "filename")
        plan = request(base, route, params(src))
        assert plan["other_projects"] == ["Project Two"]
        approval = dict(rows=[2], live_approval=True, notebook_profile="contentflow")
        run = f"workspace/1/quick/{plan['id']}/run"
        rejected(base, run, approval, "another project")
        project = store.project(1)
        store.save_project(1, dict(project, output_dir="output/Changed"))
        rejected(base, run, dict(approval, confirm_source=True), "Output")
        assert not store.jobs(1)
        tj = request(base, f"workspace/{p}/quick/preview", params(other))
        assert tj["included"][0]["filename"] == "28-TJMB-{title}.mp4"
        result = request(base, f"workspace/{p}/quick/{tj['id']}/run", dict(approval, confirm_source=True))
        wait_for_batch(store, result["batch_id"])
        assert store.jobs(p)[0]["output_path"] == str(tmp_path / "output/TJMB/28-TJMB-Demo video.mp4")
        assert not store.jobs(1)


def test_actual_chrome_launch_path_has_no_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    launch = AsyncMock(return_value=SimpleNamespace(close=AsyncMock()))

    @asynccontextmanager
    async def playwright():
        yield SimpleNamespace(chromium=SimpleNamespace(launch_persistent_context=launch))

    monkeypatch.setattr(notebook_workflow, "async_playwright", playwright)
    settings = JobStore(tmp_path / "live.db").settings()

    async def run():
        with pytest.raises(AccountBlocked):
            async with notebook_context(settings):
                pytest.fail("A missing key cannot launch a default profile")
        for key in ("notebook-" + "a"*32, "notebook-" + "b"*32):
            async with notebook_context(dict(settings, notebook_profile=key)):
                assert launch.call_args.args[0] == tmp_path / "browser_profiles" / key
                assert launch.call_args.kwargs["chromium_sandbox"]
        assert launch.await_count == 2
    asyncio.run(run())


@pytest.mark.parametrize("observed", ["different@example.com", None])
def test_worker_rejects_missing_or_switched_google_identity(monkeypatch, observed):
    page = MagicMock(url=config.NOTEBOOK_URL)
    locator = MagicMock()
    locator.or_.return_value = locator.filter.return_value = locator
    locator.count = AsyncMock(return_value=0)
    page.get_by_role.return_value = page.get_by_text.return_value = locator
    monkeypatch.setattr(notebook_workflow, "visible_account", AsyncMock(return_value=observed))
    adapter = NotebookPage(page, dict(navigation_ms=1000, verified_account="intended@example.com"))
    for action in ("creating", "generating"):
        with pytest.raises(AccountBlocked, match="missing or different") as blocked:
            asyncio.run(adapter.check_account(**{action: True}))
        assert "intended@example.com" in str(blocked.value)
        assert (observed or "no verifiable email") in str(blocked.value)
    page.click.assert_not_called()



def test_inconsistent_legacy_pending_group_is_preserved_and_cannot_run(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    app = create_app(tmp_path / "live.db", live=True)
    with local_server(app) as base:
        store = app.state.store
        verified(store, "contentflow", "original@example.com")
        request(base, "projects", dict(name="Bendigo", prefix="TJMB"))
        source = upload(base, 2)
        plan = request(base, "workspace/1/quick/preview", params(source))
        plan.update(output_setting="output/TJMB", output_dir=str(tmp_path / "output/TJMB"), quick_group=1)
        plan.pop("verified")
        plan["quick"]["output_dir"] = "output/TJMB"
        record = plan["included"][0]
        with store.transaction() as db:
            db.execute("UPDATE execution_plans SET approved_at=CURRENT_TIMESTAMP,snapshot=? WHERE id=?",
                       (json.dumps(plan), plan["id"]))
            db.execute("""INSERT INTO jobs(project_id,record_id,sequence,sequence_key,blog_keyword,blog_url,prompt)
                          VALUES (1,'2','29',29,'fixture','https://example.com','unchanged')""")
            db.execute("INSERT INTO workflow_jobs VALUES (1,?,'queue_video',?)", (plan["id"], json.dumps(record)))
        before = store.job(1)
        assert request(base, "workspace/1/quick/preset") is None
        rejected(base, "batches", dict(project_id=1, ids=[1], live_approval=True, notebook_profile="contentflow",
                                        selection_revision=plan["selection_revision"]), "Output")
        assert store.job(1) == before and store.rows("SELECT * FROM batches") == []


def test_verify_saves_actual_email_and_never_rebinds_on_mismatch(tmp_path, monkeypatch):
    from notebook_connections import NotebookConnections
    from batch_manager import BatchManager
    import notebook_connections

    monkeypatch.setattr(config, "ROOT", tmp_path)
    store = JobStore(tmp_path / "local.db")
    manager = BatchManager(store, None)
    page = MagicMock(url=config.NOTEBOOK_URL)
    page.is_closed.return_value = False
    page.goto = AsyncMock(return_value=None)
    control = MagicMock()
    control.or_.return_value = control.filter.return_value = control
    control.count = AsyncMock(return_value=1)
    control.is_enabled = AsyncMock(return_value=True)
    control.get_attribute = AsyncMock(return_value="Google Account: Person (actual@example.com)")
    empty = MagicMock()
    empty.or_.return_value = empty.filter.return_value = empty
    empty.count = AsyncMock(return_value=0)
    page.get_by_text.return_value = empty
    page.get_by_role.side_effect = lambda role, name: empty if name == notebook_workflow.SIGN_IN_NAME else control
    monkeypatch.setattr(notebook_connections, "interface_state", AsyncMock(return_value="ready"))

    @asynccontextmanager
    async def context(settings):
        config.BrowserConfig().profile_path(settings["notebook_profile"]).mkdir(parents=True, exist_ok=True)
        yield SimpleNamespace(pages=[page])

    async def run():
        notebook = NotebookConnections(store, manager, context=context)
        from notebook_connections import AccountSwitch
        states = AsyncMock(side_effect=["sign_in", "ready", "sign_in", "ready", "ready"])
        monkeypatch.setattr(notebook_connections, "interface_state", states)
        notebook.switch_account(AccountSwitch(name="label@example.com"))
        key = notebook.selected()
        assert key != "contentflow"
        await notebook.task
        assert notebook.status()["verified"]
        notebook.select("contentflow")
        notebook.switch_account(AccountSwitch(key=key))
        await notebook.task
        status = NotebookConnections(JobStore(store.path), manager).status()
        assert status["verified"] and status["verified_account"] == "actual@example.com"
        assert status["verified_at"] and status["selected"] == key
        assert status["profiles"][-1]["email"] == "actual@example.com"
        assert page.goto.await_count == 2
        assert all(call.args[0] == config.NOTEBOOK_URL for call in page.goto.await_args_list)
        control.get_attribute.return_value = "Google Account: Different (other@example.com)"
        notebook.start()
        await notebook.task
        assert notebook.status()["state"] == "mismatch"
        assert notebook.status()["account"] == "other@example.com"
        assert not notebook.status()["verified"] and notebook.status()["verified_account"] == "actual@example.com"
    asyncio.run(run())


def test_live_confirmation_in_chrome_with_verified_fixture(tmp_path, monkeypatch):
    import os
    if os.environ.get("CONTENTFLOW_TEST_CHROME") != "1":
        pytest.skip("Enable the isolated Chrome acceptance test.")
    from playwright.sync_api import sync_playwright, expect

    monkeypatch.setattr(config, "ROOT", tmp_path)
    app = create_app(tmp_path / "test.db", live=True, session=demo_session)
    with local_server(app) as base, sync_playwright() as playwright:
        store = app.state.store
        key = request(base, "notebook/profiles", {"name":"Personal fixture"})["id"]
        request(base, f"notebook/profiles/{key}/select", {})
        verified(store, key, "synthetic@example.com")
        upload(base, 2)
        p = request(base, "projects", dict(name="Bendigo", prefix="TJMB"))["id"]
        raw = ("Topic,Blog URL,Sequence,Prompt\n" + "".join(
            f"Topic {n},https://example.com/{n},{n},Prompt about record {n}\n" for n in (1, 2))).encode()
        with urlopen(upload_url(base, p, "different-name.csv", raw)) as response:
            assert response.status == 200
        browser = playwright.chromium.launch_persistent_context(tmp_path / "dashboard", channel="chrome",
            chromium_sandbox=True, viewport={"width": 390, "height": 820}, timeout=15000)
        try:
            page = browser.pages[0]
            page.set_default_timeout(8000)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(base)
            page.locator("#advanced-notebook summary").first.click()
            page.locator("#use-dedicated").check()
            expect(page.locator("#notebook-status")).to_contain_text("synthetic@example.com")
            posts = []
            page.on("request", lambda req: posts.append(req.url) if req.method == "POST" else None)
            page.get_by_role("button", name="Switch Google Account", exact=True).click()
            expect(page.locator("#account-picker")).to_be_visible()
            expect(page.locator("#account-choice")).to_have_value("")
            expect(page.locator("#account-choice")).to_contain_text("synthetic@example.com")
            page.locator("#account-choice").select_option("new")
            expect(page.locator("#account-label")).to_be_visible()
            page.locator("#account-cancel").click()
            assert not any("/google/connect" in url for url in posts)
            expect(page.locator("#source-ownership")).to_contain_text("Bendigo")
            page.locator("#quick-preview").click()
            page.locator("#record-cards input[data-row='2']").check()
            expect(page.locator("#approval-details")).to_contain_text("synthetic@example.com")
            expect(page.locator("#approval-details")).to_contain_text("FBE")
            expect(page.locator("#quick-approval")).to_be_disabled()
            page.locator("#source-confirm").check()
            page.locator("#quick-approval").check()
            expect(page.locator("#quick-start")).to_be_enabled()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.locator("#record-cards input[data-row='3']").check()
            expect(page.locator("#quick-start")).to_be_disabled()
            expect(page.locator("#quick-approval")).not_to_be_checked()
            page.locator("#notebook-profile").select_option("contentflow")
            expect(page.locator("#quick-results")).to_be_hidden()
            expect(page.locator("#quick-start")).to_be_disabled()
            assert not store.jobs(1) and not errors
        finally:
            browser.close()


def test_switch_endpoint_uses_only_requested_notebook_session(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    app = create_app(tmp_path / "switch.db", live=True, session=demo_session)
    with local_server(app) as base:
        store = app.state.store
        source = upload(base, 2)
        opened = []
        consent = MagicMock()
        monkeypatch.setattr(app.state.google, "begin", consent)

        async def connect(key, settings, manual):
            opened.append((key, settings["notebook_profile"], manual))
            verified(store, key, "fixture@example.com")

        monkeypatch.setattr(app.state.notebook, "check", connect)
        route = "notebook/switch-account"
        rejected(base, route, {}, "Select a saved")
        rejected(base, route, {"key": "missing"}, "registered")
        assert not opened
        key = request(base, route, {"name": "Personal fixture"})["selected"]
        assert key != "contentflow"
        assert request(base, "notebook/status")["verified"]
        request(base, "notebook/profiles/contentflow/select", {})
        request(base, route, {"key": key})
        assert request(base, "notebook/status")["selected"] == key
        assert opened == [(key, key, False)] * 2
        consent.assert_not_called()
        plan = request(base, "workspace/1/quick/preview", params(source))
        assert plan["verified_account"] == "fixture@example.com"
        assert len(plan["included"]) == 2 and not store.jobs(1)


@pytest.mark.parametrize("legacy", [True, False])
def test_chrome_submit_new_profile_from_disconnected_original(tmp_path, monkeypatch, legacy):
    import os
    import re
    import notebook_connections
    if os.environ.get("CONTENTFLOW_TEST_CHROME") != "1":
        pytest.skip("Enable the isolated Chrome acceptance test.")
    from playwright.sync_api import sync_playwright, expect

    monkeypatch.setattr(config, "ROOT", tmp_path)
    app = create_app(tmp_path / "switch.db", live=True, session=demo_session)
    if legacy:
        # Reproduce the running server's generic /notebook/{action} validation.
        app.router.routes[:] = [r for r in app.routes if r.path != "/api/notebook/switch-account"]

    tab = MagicMock(url=config.NOTEBOOK_URL)
    tab.is_closed.return_value = False
    tab.goto = AsyncMock(return_value=None)
    launch = AsyncMock(return_value=SimpleNamespace(pages=[tab], close=AsyncMock()))

    @asynccontextmanager
    async def fake_playwright():
        yield SimpleNamespace(chromium=SimpleNamespace(launch_persistent_context=launch))

    monkeypatch.setattr(notebook_workflow, "async_playwright", fake_playwright)
    monkeypatch.setattr(notebook_connections, "interface_state",
                        AsyncMock(side_effect=["sign_in", "authenticated_homepage"]))
    monkeypatch.setattr(NotebookPage, "check_account", AsyncMock())
    monkeypatch.setattr(notebook_connections, "visible_account", AsyncMock(return_value="verified@example.com"))
    with local_server(app) as base, sync_playwright() as pw:
        request(base, "notebook/disconnect", {})
        browser = pw.chromium.launch_persistent_context(tmp_path / "dashboard", channel="chrome",
            chromium_sandbox=True, viewport={"width": 390, "height": 820}, timeout=15000)
        try:
            page = browser.pages[0]
            page.set_default_timeout(8000)
            posts = []
            page.on("request", lambda req: posts.append(req.url) if req.method == "POST" else None)
            page.goto(base)
            page.locator("#advanced-notebook summary").first.click()
            page.locator("#use-dedicated").check()
            page.locator("#notebook-switch").click()
            page.locator("#account-choice").select_option("new")
            page.locator("#account-label").fill("Personal Gmail Account")
            with page.expect_response("**/api/notebook/switch-account") as capture:
                page.locator("#account-submit").click()
            response = capture.value
            assert response.request.post_data_json == {"name": "Personal Gmail Account"}
            assert response.status == (422 if legacy else 200)
            if legacy:
                assert response.json()["detail"][0]["loc"] == ["path", "action"]
            expect(page.locator("#account-picker")).to_be_hidden()
            expect(page.locator("#notebook-status")).to_contain_text("verified@example.com", timeout=8000)
            status = request(base, "notebook/status")
            key = status["selected"]
            assert re.fullmatch("notebook-[0-9a-f]{32}", key)
            assert status["verified"] and len(status["profiles"]) == 2
            assert launch.await_count == 1 and launch.call_args.args[0] == tmp_path / "browser_profiles" / key
            assert launch.call_args.kwargs["chromium_sandbox"] and not launch.call_args.kwargs["headless"]
            assert tab.goto.await_args.args[0] == config.NOTEBOOK_URL
            assert not any("/google/" in url for url in posts)
            assert not app.state.store.jobs(1)
        finally:
            browser.close()
