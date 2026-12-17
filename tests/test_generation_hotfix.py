"""v0.4.4 recovery and current Studio controls, isolated from live services."""
import asyncio
from contextlib import asynccontextmanager
import os
from pathlib import Path

import pytest
from playwright.async_api import async_playwright

from batch_manager import BatchManager
from demo_workflow import DemoPage
from notebook_workflow import NotebookPage
from test_queue_v040 import seeded
from test_source_hotfix import EMAIL, NOTEBOOK, SOURCE

PROMPT = "  Keep ALL of this!\nLine 2 \u2014 don't truncate.  " + "x" * 1500
HTML = """<button aria-label="Google Account: Test (fixture@example.com)">User</button>
<main><textarea placeholder="Describe your own"></textarea></main>
<aside aria-label="Sources"><source-item style="display:block" aria-busy="true">
<button aria-expanded="false" onclick="this.nextElementSibling.dataset.websiteUrl='https://example.com/article?item=10';this.setAttribute('aria-expanded','true')">Show source details</button>
<span>Website</span>
<input type="checkbox" aria-label="Use website"></source-item></aside>
<input aria-label="Notebook title" value="Saved notebook">
<section aria-label="Studio">
<div role="group" aria-label="Video Overview" onmouseenter="document.querySelector('#edit').hidden=false">
<button onclick="window.wrong=true">Video Overview</button>
<button id="edit" hidden aria-describedby="hint" onclick="document.querySelector('dialog').showModal()">pencil</button>
<span id="hint" hidden>Customize Video Overview</span></div>
</section>
<dialog><h2>Customize Video Overview</h2>
<button role="radio" aria-checked="false" id="short" onclick="window.shortClicks++;this.setAttribute('aria-checked','true')">Short New A brief video overview</button>
<button role="radio" aria-checked="false" onclick="window.wrong=true">Explainer</button>
<label>Choose language<select aria-label="Choose language"><option>French</option><option>English</option></select></label>
<h3>What should the video focus on?</h3><label>Custom topic<textarea placeholder="Describe your own"
 oninput="window.inputs++;setTimeout(()=>document.querySelector('#now').disabled=false,120)"></textarea></label>
<label><input type="checkbox" checked>Review producer notes</label>
<button onclick="window.wrong=true">Generate later</button>
<button id="now" disabled onclick="startVideo()">Generate now</button></dialog>
<script>
window.inputs=window.shortClicks=window.clicks=0;
setTimeout(()=>document.querySelector('source-item').removeAttribute('aria-busy'),200);
function startVideo(){
 window.clicks++;
 document.querySelector('dialog').close();
 const row=document.createElement('artifact-library-item');
 row.style.display='block';
 row.innerHTML='<div>Video Overview</div><div>Generating...</div>';
 document.querySelector('section').append(row);
}
</script>"""


# The imported row has no visible URL. Only the guide exposes its metadata.
GUIDE = """<aside aria-label="Sources">
<button onclick="window.wrong=true">Add sources</button>
<ul><li role="listitem" data-source-id="abc">
<input type="checkbox" checked onclick="window.wrong=true">
<button aria-haspopup="menu" onclick="window.wrong=true">More options</button>
<button title="A generated website title" onclick="openGuide()">A generated web?</button>
</li></ul></aside>
<script>
window.titles=0;
function openGuide() {
  window.titles++;
  const panel=document.querySelector('aside');
  panel.innerHTML=`<h2>Source guide</h2><h3>A generated website title</h3>
    <input type="checkbox" checked aria-label="Use website">
    <header data-original-url="https://example.com/article?item=10"></header>
    <p data-source-summary>Source summary</p>
    <article aria-busy="true"><a href="https://example.com/article?item=10">Article link</a></article>`;
  panel.querySelector('header').textContent='Website';
  setTimeout(()=>panel.querySelector('article').removeAttribute('aria-busy'),150);
}
</script><h1>Untitled notebook</h1>
<section aria-label="Studio">
<button onclick="window.wrong=true">Audio Overview</button>
<button onclick="document.querySelector('dialog').showModal()">Video Overview</button>
</section>"""
FOCUS = """<div role="radiogroup" aria-label="Focus">
<button role="radio" aria-checked="true">Suggested topic</button>
<button role="radio" aria-checked="false" onclick="this.previousElementSibling.setAttribute('aria-checked','false');
this.setAttribute('aria-checked','true')">Custom topic</button></div>"""
GUIDED_HTML = (HTML[:HTML.index('<aside')] + GUIDE + HTML[HTML.index('<dialog>'):]).replace(
    '<label>Custom topic', FOCUS + '<label>Custom topic').replace(
    "setTimeout(()=>document.querySelector('source-item').removeAttribute('aria-busy'),200);", "")


@pytest.mark.skipif(os.getenv("CONTENTFLOW_TEST_CHROME") != "1", reason="Isolated Chrome fixture")
def test_guide_recovery_focus_and_identity(tmp_path):
    async def run():
        async with async_playwright() as pw:
            browser = await pw.chromium.launch_persistent_context(tmp_path / "guide", channel="chrome",
                                                                  chromium_sandbox=True, timeout=15000)
            try:
                tab = browser.pages[0]
                await tab.route("**/*", lambda route: route.fulfill(content_type="text/html", body=GUIDED_HTML))
                await tab.goto(NOTEBOOK)
                script = Path("chrome_extension/notebook.js").read_text(encoding="utf8")
                async def step(operation, email=EMAIL):
                    return await tab.evaluate("cmd => { " + script +
                        "\nreturn notebookStep({...cmd,trace:true,deadline:Date.now()+3000}); }",
                        dict(operation=operation, email=email,
                             args=dict(url=NOTEBOOK, source=SOURCE, language="English", prompt=PROMPT)))
                await tab.evaluate("""() => {
                  const list = document.querySelector('ul');
                  list.hidden = true;
                  document.querySelector('aside').insertAdjacentHTML('afterbegin',
                    '<form><button type="button">Web</button><input placeholder="Search the web for new sources">' +
                    '<button type="button" aria-label="Search">Go</button></form>');
                  document.querySelector('form [aria-label=Search]').onclick=()=>list.hidden=false;
                }""")
                assert (await step("prepareSource"))["value"] == "web"
                assert await tab.locator('form input').input_value() == SOURCE
                assert (await step("submitSource"))["stages"] == ["web_search_submitted"]
                result = await step("verifySource")
                assert result["stages"] == ["source_title_found","source_title_clicked","source_guide_opened"]
                assert (await step("verifySource"))["value"] == "verified"
                assert await tab.evaluate("titles===1 && !window.wrong")
                await tab.locator('header').evaluate("el=>el.dataset.originalUrl='https://example.com/other'")
                assert (await step("verifySource"))["error"] == "guideIdentity"
                await tab.locator('header').evaluate("(el,url)=>el.dataset.originalUrl=url", SOURCE)
                await tab.locator('dialog textarea').evaluate("""el => {
                  el.addEventListener('input', () => setTimeout(() => {
                    el.value='A suggested topic';
                    const group=document.querySelector('[role=radiogroup]');
                    group.firstElementChild.setAttribute('aria-checked','true');
                    group.lastElementChild.setAttribute('aria-checked','false');
                  },40), {once:true});
                }""")
                assert (await step("prepareShort"))["value"] == "ok"
                assert await tab.evaluate("inputs===2")
                assert await tab.locator('dialog textarea').input_value() == PROMPT
                assert (await step("generate", "other@example.com"))["error"] == "mismatch"
                await tab.locator('dialog').evaluate("el=>el.insertAdjacentHTML('beforeend','<p>Video generation quota reached</p>')")
                assert (await step("generate"))["error"] == "quota"
                await tab.locator('dialog p').evaluate("el=>el.remove()")
                await tab.evaluate("""() => {
                  const group = document.querySelector('[role=radiogroup]');
                  group.firstElementChild.setAttribute('aria-checked','true');
                  group.lastElementChild.setAttribute('aria-checked','false');
                }""")
                assert (await step("generate"))["error"] == "focus"
                assert (await step("prepareShort"))["value"] == "ok"
                assert (await step("generate"))["value"] == "ok"
                assert await tab.evaluate("clicks===1 && titles===1 && shortClicks===1 && !window.wrong")
                assert (await step("video"))["generating"]
                assert (await step("generate"))["error"] == "existingVideo"
            finally:
                await browser.close()
    asyncio.run(run())


@pytest.mark.skipif(os.getenv("CONTENTFLOW_TEST_CHROME") != "1", reason="Isolated Chrome fixture")
def test_studio_short_and_generate_now(tmp_path):
    async def run():
        async with async_playwright() as pw:
            browser = await pw.chromium.launch_persistent_context(
                tmp_path / "studio", channel="chrome", chromium_sandbox=True, timeout=15000)
            try:
                tab = browser.pages[0]
                await tab.route("**/*", lambda route: route.fulfill(content_type="text/html", body=HTML))
                await tab.goto(NOTEBOOK)
                page = NotebookPage(tab, dict(verified_account=EMAIL, navigation_ms=5000))
                page.expected_notebook = "/notebook/abc-123"
                page.video_language = "English"
                script = Path("chrome_extension/notebook.js").read_text(encoding="utf8")
                async def step(operation, **extra):
                    return await tab.evaluate("cmd => { " + script +
                        "\nreturn notebookStep({...cmd,deadline:Date.now()+2400}); }",
                        dict(operation=operation, email=EMAIL,
                             args=dict(url=NOTEBOOK, source=SOURCE, language="English", prompt=PROMPT) | extra))

                # A modal can mask the app shell while its account and source stay rendered.
                await tab.evaluate("""() => {
                  const shell = document.createElement('div');
                  const dialog = document.querySelector('dialog');
                  while (document.body.firstChild !== dialog) shell.append(document.body.firstChild);
                  document.body.prepend(shell);
                  document.querySelector('#edit').addEventListener('click', () =>
                    shell.setAttribute('aria-hidden','true'));
                  dialog.addEventListener('close', () => shell.removeAttribute('aria-hidden'));
                  dialog.insertAdjacentHTML('afterbegin','<section aria-label="Sources">1 source</section>');
                  const card = document.createElement('div');
                  card.setAttribute('aria-selected','false');
                  card.textContent='New Short A brief video overview';
                  card.onclick=()=>{window.shortClicks++;card.setAttribute('aria-selected','true')};
                  document.querySelector('#short').replaceWith(card);
                  document.querySelector('#now').previousElementSibling.setAttribute('aria-label','Generate');
                }""")
                assert await page.verify_source(SOURCE)
                assert not await page.has_video()
                await page.prepare_short(PROMPT)
                assert await tab.locator("dialog textarea").input_value() == PROMPT
                assert not await tab.locator("main textarea").input_value()
                assert await tab.locator("select").input_value() == "English"
                assert not await tab.locator("dialog input").is_checked()
                assert await tab.locator("aside input").is_checked()
                assert await tab.evaluate("shortClicks===1 && inputs===1 && !window.wrong && clicks===0")
                await page.prepare_short(PROMPT)
                assert await tab.evaluate("shortClicks===1 && inputs===1")
                await tab.evaluate("document.querySelector('#now').disabled=true")
                assert (await step("generate"))["error"] == "generate"
                await tab.evaluate("document.querySelector('#now').disabled=false")
                await tab.locator('dialog section').evaluate("""el => {
                  el.innerHTML='<input type="checkbox" checked data-source-url="https://example.com/other">';
                }""")
                assert (await step("generate"))["error"] == "sourceSelection"
                await tab.locator('dialog section').evaluate("el => el.textContent='1 source'")
                assert (await step("generate", prompt="changed"))["error"] == "promptChanged"
                assert (await step("generate", source="https://example.com/wrong"))["error"] == "sourceAttachment"
                assert (await step("generateLater"))["error"] == "generateLater"
                assert await tab.evaluate("clicks===0 && !window.wrong")
                await page.submit_generation()
                assert await tab.evaluate("clicks===1 && !window.wrong")
                assert (await step("video"))["generating"]
                assert (await step("generate"))["error"] == "existingVideo"
                await tab.evaluate("""document.querySelector('artifact-library-item').innerHTML=
                    '<span>Video Overview</span><h3>Complete video title</h3><button>Play</button>'""")
                assert (await step("video"))["value"] == "Complete video title"
                assert await tab.evaluate("clicks===1 && !window.wrong")
            finally:
                await browser.close()
    asyncio.run(run())


@pytest.mark.parametrize("outcome", ["existing", "started", "ambiguous"])
def test_resume_source_intent_no_recreation_or_blind_retry(tmp_path, monkeypatch, outcome):
    store = seeded(tmp_path, monkeypatch)
    store.transition(1, "blocked", checkpoint="source_intent", notebook_url=NOTEBOOK)
    actions = []

    class Page(DemoPage):
        async def open(self, url):
            assert url == NOTEBOOK
        async def create(self):
            pytest.fail("must not create a second notebook")
        async def submit_source(self):
            pytest.fail("must not submit the source again")
        async def verify_source(self, url):
            assert url == store.job(1)["blog_url"]
            actions.append("verified")
            return True
        async def has_video(self):
            return outcome == "existing"
        async def prepare_short(self, prompt):
            assert prompt == store.job(1)["prompt"]
            actions.append("prepared")
        async def submit_generation(self):
            assert store.job(1)["checkpoint"] == "generation_intent"
            actions.append("clicked")
        async def wait_video(self, generating, gate):
            if outcome != "existing":
                assert not store.rows("SELECT id FROM events WHERE status='generation_confirmed'")
            if outcome == "ambiguous":
                return None
            generating()
            return "Video title"

    class Browser:
        @asynccontextmanager
        async def job_page(self):
            yield Page()
    @asynccontextmanager
    async def session(settings):
        yield Browser()
    async def run():
        manager = BatchManager(store, session, live=False)
        manager.start(1, [1])
        await manager.task
        if outcome == "ambiguous":
            assert store.job(1)["checkpoint"] == "generation_intent"
            manager.start(1, [1])
            await manager.task
    asyncio.run(run())
    assert actions == (["verified"] if outcome == "existing" else ["verified", "prepared", "clicked"])
    assert store.job(1)["status"] == ("blocked" if outcome == "ambiguous" else "completed")
    assert len(store.rows("SELECT id FROM events WHERE status='generation_confirmed'")) == int(outcome == "started")


@pytest.mark.skipif(os.getenv("CONTENTFLOW_TEST_CHROME") != "1", reason="Isolated Chrome fixture")
def test_one_start_recovers_two_sources_and_downloads_in_order(tmp_path, monkeypatch):
    import base64
    import config
    from demo_workflow import DEMO_MP4

    store = seeded(tmp_path, monkeypatch, count=2)
    # Both adapters must resolve to the same isolated temporary output directory.
    monkeypatch.setattr(config, "DEMO_OUTPUT_DIR", config.OUTPUT_DIR)
    for n in (1, 2):
        with store.transaction() as db:
            db.execute("UPDATE jobs SET prompt=? WHERE id=?", (f"  Record {n}!\nSecond line {n}.  ", n))
        store.transition(n, "blocked", checkpoint="source_intent", notebook_url=NOTEBOOK + str(n))
    downloads = []
    async def run():
        async with async_playwright() as pw:
            browser = await pw.chromium.launch_persistent_context(
                tmp_path / "batch", channel="chrome", chromium_sandbox=True, accept_downloads=True, timeout=15000)
            try:
                async def fixture(route):
                    if route.request.url not in (NOTEBOOK + "1", NOTEBOOK + "2"):
                        return await route.abort()
                    n = int(route.request.url[-1])
                    media = base64.b64encode(DEMO_MP4).decode()
                    html = GUIDED_HTML.replace(SOURCE, store.job(n)["blog_url"]).replace(
                        "document.querySelector('section').append(row);",
                        """document.querySelector('section').append(row);
                        setTimeout(() => {
                          row.innerHTML = '<span>Video Overview</span><h3>Full saved title</h3><button>Play</button>';
                          const menu = document.createElement('button');
                          menu.setAttribute('aria-label','More options');
                          menu.setAttribute('aria-controls','actions');
                          menu.textContent='...';
                          menu.onclick=()=>document.querySelector('#actions').hidden=false;
                          row.append(menu);
                        },650);""")
                    # Row selection survives a guide that replaces the list and hides its checkbox.
                    html = html.replace("panel.innerHTML=", "panel.dataset.sourceId='abc';panel.innerHTML=").replace(
                        '<input type="checkbox" checked aria-label="Use website">', '')
                    if n == 2:
                        # Only the registered list row has the original URL.
                        original = f'data-original-url="{store.job(n)["blog_url"]}"'
                        html = html.replace(original, "").replace('data-source-id="abc"', 'data-source-id="abc" ' + original)
                    html += f'<div role="menu" id="actions" hidden><button role="menuitem">Delete</button><a role="menuitem" download="fixture.mp4" href="data:video/mp4;base64,{media}">Download</a></div>'
                    await route.fulfill(content_type="text/html", body=html)

                class Browser:
                    @asynccontextmanager
                    async def job_page(self):
                        tab = await browser.new_page()
                        await tab.route("**/*", fixture)
                        page = NotebookPage(tab, dict(verified_account=EMAIL, navigation_ms=5000, generation_seconds=8))
                        page.video_language = "English"
                        yield page
                        assert await tab.evaluate("clicks===1 && !window.wrong")
                        downloads.append(await tab.locator("dialog textarea").input_value())
                        await tab.close()

                @asynccontextmanager
                async def session(settings):
                    yield Browser()

                manager = BatchManager(store, session, live=False)
                manager.start(1, [1, 2])
                await asyncio.wait_for(manager.task, 45)
                assert downloads == [store.job(n)["prompt"] for n in (1, 2)], [j["error"] for j in store.jobs(1)]
                for n in (1, 2):
                    job = store.job(n)
                    assert job["status"] == "completed" and job["download_status"] == "validated"
                    assert Path(job["output_path"]).name == f"{n:02}-FBE-Full saved title.mp4"
                    assert Path(job["output_path"]).read_bytes() == DEMO_MP4
                    history = [e["status"] for e in store.rows(
                        "SELECT status FROM events WHERE job_id=? ORDER BY id", (n,))]
                    assert history.count("source_title_clicked") == history.count("video_overview_clicked") == 1
                    assert history.count("generate_now_clicked") == history.count("generation_confirmed") == 1
                    assert history.index("generate_now_clicked") < history.index("generation_confirmed") < history.index("downloaded")
            finally:
                await browser.close()
    asyncio.run(run())
