"""Only locally fulfilled Notebook pages, temporary profiles and databases."""
import asyncio
import json
import os
from pathlib import Path
from contextlib import asynccontextmanager

import pytest
from playwright.async_api import async_playwright

from batch_manager import BatchManager, ControlFailure
from demo_workflow import DemoPage
from notebook_workflow import NotebookPage
from test_queue_v040 import seeded

SOURCE = "https://example.com/article?item=10"
NOTEBOOK = "https://notebook.google.com/notebook/abc-123"
EMAIL = "fixture@example.com"
HEADER = """<button aria-label="Google Account: Test (fixture@example.com)">Account</button>
<main aria-label="Chat"><textarea placeholder="Search the web for new sources"></textarea>
<button aria-label="Search" onclick="window.wrong=true">Send</button></main>
<aside aria-label="Sources">"""
SEARCH = """<form onsubmit="return false">
<div contenteditable="true" aria-placeholder="Search the web for new sources"
 oninput="document.querySelector('#submit').disabled=false"></div>
<button type="button" id="submit" aria-label="Submit search" disabled onclick="search()">arrow_forward</button></form>
<div hidden id="results" data-search-results>
<article><input type="checkbox" checked><a href="https://example.com/article?item=11">Other</a></article>
<article><input type="checkbox"><a href="https://example.com/article/?item=10">Target</a></article>
<button onclick="attach()">Import</button></div>
<script>
function search() {
 window.searches = (window.searches || 0)+1;
 document.querySelector('#results').hidden=false;
}
function attach() {
 const boxes = document.querySelectorAll('article input');
 if (boxes[0].checked || !boxes[1].checked) window.wrong=true;
 document.querySelector('#results').remove();
 const source=document.createElement('source-card');
 source.style.display="block";
 source.textContent="Electricians";
 source.dataset.originalUrl="https://example.com/article/?item=10";
 source.setAttribute("aria-busy","true");
 document.querySelector('aside').append(source);
 setTimeout(()=>source.removeAttribute("aria-busy"),100);
}
</script></aside>"""


@pytest.mark.skipif(os.getenv("CONTENTFLOW_TEST_CHROME") != "1", reason="Isolated Chrome fixtures")
def test_chrome_sources(tmp_path):
    async def run():
        async with async_playwright() as pw:
            browser = await pw.chromium.launch_persistent_context(tmp_path / "fixture",channel="chrome",
                chromium_sandbox=True,timeout=15000)
            try:
                tab = browser.pages[0]
                await tab.route("**/*",lambda route: route.fulfill(content_type="text/html",body=HEADER+"</aside>"))
                await tab.goto(NOTEBOOK)
                page = NotebookPage(tab,dict(verified_account=EMAIL,navigation_ms=5000))
                page.expected_notebook = "/notebook/abc-123"
                for mode in ("Web","Drive"):
                    control = """<button aria-expanded="false" aria-controls="modes"
                      onclick="window.modeClicks=(window.modeClicks||0)+1;this.setAttribute('aria-expanded','true');document.querySelector('#modes').hidden=false">""" + mode + """</button>
                      <div role="menu" hidden id="modes"><button role="menuitem"
                      onclick="const b=this.parentElement.previousElementSibling;b.textContent='Web';b.setAttribute('aria-expanded','false');this.parentElement.hidden=true">Web</button></div>"""
                    await tab.set_content(HEADER+control+SEARCH)
                    await tab.evaluate("window.modeClicks=window.searches=0")
                    assert await page.prepare_source(SOURCE) == "web"
                    assert await tab.evaluate("window.modeClicks") == (mode == "Drive")
                    assert await tab.locator("[contenteditable]").text_content() == SOURCE
                    await page.submit_source()
                    assert await page.verify_source(SOURCE)
                    assert await page.prepare_source(SOURCE) == "observing"
                    assert await tab.evaluate("window.searches===1 && !window.wrong")
                    assert not await tab.locator("main textarea").input_value()
                await tab.set_content(HEADER+"""<button onclick="document.querySelector('dialog').showModal()">Add sources</button>
                    </aside><dialog><button onclick="document.querySelector('input').hidden=false">Website</button>
                    <input type="url" hidden><button onclick="const a=document.createElement('a');a.href=document.querySelector('input').value;a.textContent='Article';document.querySelector('aside').append(a);this.parentElement.close()">Insert</button></dialog>""")
                assert await page.prepare_source(SOURCE) == "website"
                await page.submit_source()
                assert await page.verify_source(SOURCE)
                await tab.set_content(HEADER+'<button>Web</button>'+SEARCH.replace("item=10","item=12"))
                await page.prepare_source(SOURCE)
                with pytest.raises(ControlFailure,match="intended website"):
                    await page.submit_source()
                assert not await tab.evaluate("Boolean(window.wrong)")
                await tab.set_content(HEADER+'<button>Web</button><input type="search" aria-label="Search web"><input aria-label="Search web"></aside>')
                with pytest.raises(ControlFailure) as error:
                    await page.prepare_source(SOURCE)
                assert error.value.diagnostic["candidates"] == 2
                await tab.set_content(HEADER+'<button>Web</button><input type="search" placeholder="Search the web for new sources"><button aria-label="Search" disabled>Go</button></aside>')
                script = Path("chrome_extension/notebook.js").read_text(encoding="utf8")
                async def probe(operation="prepareSource"):
                    return await tab.evaluate("cmd => { " + script +
                        "\nreturn notebookStep({...cmd,deadline:Date.now()+2200}); }",
                        dict(operation=operation,email=EMAIL,args=dict(url=NOTEBOOK,source=SOURCE)))
                assert (await probe())["error"] == "sourceSubmit"
                assert (await probe("verifySource"))["error"] == "sourceAttachment"
                await tab.set_content(HEADER+'<p>Video generation quota reached</p></aside>')
                assert (await probe())["error"] == "quota"
                await tab.set_content(HEADER.replace(EMAIL,"wrong@example.com")+"</aside>")
                assert (await probe())["error"] == "mismatch"
            finally:
                await browser.close()
    asyncio.run(run())


@pytest.mark.parametrize("attached",[False,True])
def test_recover_registered_notebook(tmp_path,monkeypatch,attached):
    store = seeded(tmp_path,monkeypatch)
    store.transition(1,"blocked",checkpoint="notebook_created",notebook_url=NOTEBOOK)
    actions = []
    class Page(DemoPage):
        async def create(self):
            raise AssertionError("Duplicate notebook")
        async def open(self,url):
            assert url == NOTEBOOK
            actions.append("open")
        async def prepare_source(self,url):
            assert url == store.job(1)["blog_url"]
            actions.append("check")
            return "observing" if attached else "web"
        async def submit_source(self):
            actions.append("import")
        async def verify_source(self,url):
            actions.append("verified")
            return True
        async def prepare_short(self,prompt):
            assert prompt == store.job(1)["prompt"]
            actions.append("short")
        async def submit_generation(self):
            actions.append("generate")
    class Browser:
        @asynccontextmanager
        async def job_page(self):
            yield Page()
    @asynccontextmanager
    async def session(settings):
        yield Browser()
    async def run():
        manager=BatchManager(store,session,live=False)
        manager.start(1,[1])
        await manager.task
    asyncio.run(run())
    assert actions == ["open","check"] + ([] if attached else ["import"]) + ["verified","short","generate"]
    assert store.job(1)["status"] == "completed"
    assert store.job(1)["notebook_url"] == NOTEBOOK


def test_control_diagnostic_preserves_checkpoint(tmp_path,monkeypatch):
    store = seeded(tmp_path,monkeypatch)
    store.transition(1,"blocked",checkpoint="notebook_created",notebook_url=NOTEBOOK+"?token=private")
    class Page(DemoPage):
        async def open(self,url):
            pass
        async def prepare_source(self,url):
            raise ControlFailure("prepareSource","sourceInput",2,"preparing")
    class Browser:
        @asynccontextmanager
        async def job_page(self):
            yield Page()
    @asynccontextmanager
    async def session(settings):
        yield Browser()
    async def run():
        manager = BatchManager(store,session,live=False)
        manager.start(1,[1])
        await manager.task
    asyncio.run(run())
    job = store.job(1)
    assert job["status"] == "blocked" and job["checkpoint"] == "notebook_created"
    event, = store.rows("SELECT detail FROM events WHERE status='control_diagnostic'")
    assert "private" not in event["detail"]
    assert json.loads(event["detail"]) == dict(job_id=1,notebook_url=NOTEBOOK,operation="prepareSource",
        expected="sourceInput",candidates=2,state="preparing",reason=job["error"])
