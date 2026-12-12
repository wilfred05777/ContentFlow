import asyncio
import json
from pathlib import Path

from playwright.async_api import Error

from config import FBE_REFERENCE_VIDEO_TITLE
from video_inspection import is_reference_page, reference_generation_tile, reference_notebook_state, reference_opener

# Return only allow-listed match counts and element shapes, never markup, URLs or account text.
INSPECT = """expected => {
  const norm = value => (value || '').replace(/\\s+/g, ' ').trim();
  const visible = node => node.getClientRects().length > 0 && getComputedStyle(node).visibility === 'visible';
  const nodes = [...document.querySelectorAll('body *')].filter(visible);
  const titleWords = expected.replace(/^[0-9]+-[A-Z]+- */, '');
  const nearTitle = value => norm(value).includes(titleWords);
  const studio = nodes.filter(n => n.children.length === 0 && norm(n.textContent) === 'Studio');
  const titles = nodes.filter(n => ['title', 'aria-label'].some(a => norm(n.getAttribute(a)) === expected)
      || (norm(n.textContent) === expected && ![...n.children].some(c => norm(c.textContent) === expected)));
  const shape = n => ({
    tag: ['BUTTON','DIV','SPAN','LI','ARTICLE','SECTION','ASIDE','A'].includes(n.tagName) ? n.tagName : 'OTHER',
    role: ['button','listitem','row','dialog','region','complementary','menuitem','link'].includes(n.getAttribute('role'))
      ? n.getAttribute('role') : null,
    titleAttribute: norm(n.getAttribute('title')) === expected,
    ariaLabel: norm(n.getAttribute('aria-label')) === expected,
    focusable: n.tabIndex >= 0,
    customElement: n.localName.includes('-') ? n.localName : null
  });
  const nearTitles = nodes.filter(n => !titles.includes(n)
      && (['title', 'aria-label'].some(a => nearTitle(n.getAttribute(a)))
        || (n.children.length === 0 && nearTitle(n.textContent))));
  const ancestorShapes = elements => elements.slice(0, 5).map(node => {
    const chain = [];
    for (let i = 0; node && i < 7; i++, node = node.parentElement) chain.push(shape(node));
    return chain;
  });
  const downloadLabel = value => /^Download(?: video(?: overview)?)?$/i.test(norm(value));
  const downloadNodes = nodes.filter(n => ['aria-label', 'title'].some(a => downloadLabel(n.getAttribute(a)))
      || (n.children.length === 0 && downloadLabel(n.textContent)));
  const rows = [...new Set([...titles, ...nearTitles]
      .map(n => n.closest('artifact-library-item')).filter(Boolean))];
  const knownControl = /^(?:play(?: video(?: overview)?)?|more(?: options| actions)?|(?:video|artifact) options|options)$/i;
  return {
    viewport: [innerWidth, innerHeight], visibleStudioText: studio.length,
    titleMatches: titles.length,
    titleAncestors: ancestorShapes(titles),
    nearTitleAncestors: ancestorShapes(nearTitles),
    visibleVideoElements: nodes.filter(n => n.tagName === 'VIDEO').map(n => ({
      readyState: n.readyState, controls: n.controls
    })),
    downloadAncestors: ancestorShapes(downloadNodes),
    artifactControls: rows.slice(0, 5).map(row => [...row.querySelectorAll('button,[role=button]')]
      .filter(visible).slice(0, 10).map(button => ({
        label: [button.getAttribute('aria-label'), button.title, button.textContent]
          .map(norm).find(value => knownControl.test(value)) || null,
        menuPopup: ['menu', 'true'].includes(button.getAttribute('aria-haspopup')),
        hasControlsReference: button.hasAttribute('aria-controls'),
        disabled: button.matches(':disabled,[aria-disabled=true]')
      })))
  };
}"""


def write_locator_report(destination: Path, report):
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Locator report saved to {destination}", flush=True)


async def save_locator_report(page, config, destination: Path, *, probe_outcome=None):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + config.sign_in_seconds
    report = {"reference_page": False, "outcome": "reference_notebook_unverified"}
    states = []
    while not page.is_closed() and loop.time() < deadline:
        try:
            async with asyncio.timeout(min(2, max(.01, deadline - loop.time()))):
                state = await reference_notebook_state(page)
                if not states or states[-1] != state:
                    states.append(state)
                if is_reference_page(page):
                    snapshot = await page.evaluate(INSPECT, FBE_REFERENCE_VIDEO_TITLE)
                    report = {"reference_page": True, "outcome": state, **snapshot}
                    report["accessibleStudio"] = await page.get_by_role("region", name="Studio", exact=True).or_(
                        page.get_by_role("complementary", name="Studio", exact=True),
                    ).filter(visible=True).count()
                    report["semanticOpeners"] = await reference_opener(page).count()
                    report["accessibleGenerationButtons"] = await reference_generation_tile(page).count()
                    report["accessibleDownloadControls"] = await page.get_by_role(
                        "button", name="Download", exact=True,
                    ).or_(page.get_by_role("link", name="Download", exact=True)).filter(visible=True).count()
                    if state == "notebook_ready" and (report["titleMatches"] or report["semanticOpeners"]):
                        break
                else:
                    report = {"reference_page": False, "outcome": state}
        except (Error, TimeoutError):
            report.setdefault("inspection_interrupted", True)
        await asyncio.sleep(.5)
    if page.is_closed():
        report["outcome"] = "closed"
    if probe_outcome is not None:
        report["probe_outcome"] = probe_outcome
    report["states"] = states
    write_locator_report(destination, report)
    return "locator_report_saved"
