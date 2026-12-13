import asyncio
import re
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from playwright.async_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError, async_playwright

from batch_manager import AccountBlocked, JobBlocked
from browser_worker import CREATE_NAME, NOTEBOOK_LIMIT, SIGN_IN_NAME
from config import NOTEBOOK_HOSTS, NOTEBOOK_URL, BrowserConfig
from job_store import DEFAULT_NOTEBOOK_PROFILE
from download_manager import artifact_rows, download_video, record_stage
from video_inspection import DOWNLOAD_LABEL, MENU_LABEL, VIDEO_LABEL, VIDEO_LIMIT

NOTEBOOK_PATH = re.compile(r"/notebook/[0-9a-f-]+/?", re.I)
RESTRICTION = re.compile(r"access denied|your account (?:does not have access|is restricted)|verify (?:that )?you.re human", re.I)
ARTIFACTS = "artifact-library-item, :is(article, [role=article], li, [role=listitem], [role=row]):not(artifact-library-item *)"
WEB_SEARCH = re.compile(r"^Search the web for new sources$", re.I)
VIDEO_FAILED = re.compile(r"generation failed|failed to generate", re.I)
VIDEO_PENDING = re.compile(r"^(Generating|Processing|In progress|Queued)", re.I)


def notebook_url(url):
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme == "https" and parts.netloc in NOTEBOOK_HOSTS and NOTEBOOK_PATH.fullmatch(parts.path):
        return f"https://{parts.netloc}{parts.path.rstrip('/')}"
    return None


def notebook_identity(url):
    canonical = notebook_url(url) if url else None
    return urlsplit(canonical).path.lower() if canonical else None


async def unique(locator, label, timeout):
    visible = locator.filter(visible=True)
    try:
        await visible.first.wait_for(state="visible", timeout=timeout)
    except PlaywrightTimeoutError:
        raise JobBlocked(f"{label} was not found.") from None
    if await visible.count() != 1:
        raise JobBlocked(f"{label} is ambiguous.")
    return visible


class NotebookPage:
    def __init__(self, page, settings):
        self.page = page
        self.settings = settings
        self.timeout = settings["navigation_ms"]
        self.expected_notebook = None
        page.set_default_timeout(self.timeout)
        self.home = re.compile(r"^https://(?:notebook|notebooklm)\.google\.com/(?:[?#].*)?$")

    async def navigate(self, url):
        response = await self.page.goto(url, wait_until="domcontentloaded", timeout=self.timeout)
        if response and response.status in {401, 403, 429}:
            raise AccountBlocked(f"NotebookLM returned HTTP {response.status}.")
        if response and response.status >= 400:
            raise JobBlocked(f"NotebookLM returned HTTP {response.status}.")

    async def check_account(self, *, creating=False, generating=False):
        host = urlsplit(self.page.url).hostname
        if host == "accounts.google.com" or await self.page.get_by_role("button", name=SIGN_IN_NAME).or_(
            self.page.get_by_role("link", name=SIGN_IN_NAME),
        ).filter(visible=True).count():
            raise AccountBlocked("Manual Google sign-in is required in the dedicated profile.")
        if host not in NOTEBOOK_HOSTS or await self.page.get_by_text(RESTRICTION).filter(visible=True).count():
            raise AccountBlocked("Google access or account restriction is visible.")
        if self.expected_notebook and notebook_identity(self.page.url) != self.expected_notebook:
            raise JobBlocked("The tab left its assigned notebook.")
        if creating and await self.page.get_by_text(NOTEBOOK_LIMIT).filter(visible=True).count():
            raise AccountBlocked("Notebook capacity reached for this account. Review capacity in Gemini Notebook before retrying.")
        if generating and await self.page.get_by_text(VIDEO_LIMIT).filter(visible=True).count():
            raise AccountBlocked("Video generation quota reached. Wait for the service to restore availability.")

    async def prepare_create(self):
        await self.navigate(NOTEBOOK_URL)
        await self.check_account(creating=True)
        if not self.home.fullmatch(self.page.url):
            raise JobBlocked("NotebookLM home page could not be confirmed.")
        self.create_button = await unique(self.page.get_by_role("button", name=CREATE_NAME), "Create notebook", self.timeout)

    async def create(self):
        await self.create_button.click()
        try:
            await self.page.wait_for_url(lambda value: bool(notebook_url(value)), timeout=self.timeout, wait_until="commit")
        except PlaywrightTimeoutError:
            await self.check_account(creating=True)
            raise JobBlocked("Notebook creation could not be confirmed. Inspect the selected profile before retrying.") from None
        url = notebook_url(self.page.url)
        self.expected_notebook = notebook_identity(url)
        return url

    async def open(self, url):
        self.expected_notebook = notebook_identity(url)
        await self.navigate(url)
        await self.check_account()
        if not self.expected_notebook:
            raise JobBlocked("Existing notebook identity could not be confirmed.")

    async def prepare_source(self, url):
        field = await unique(self.page.get_by_role("textbox", name=WEB_SEARCH).or_(
            self.page.get_by_placeholder(WEB_SEARCH),
        ), "Web source search", self.timeout)
        option = await unique(self.page.get_by_role("button", name="Web", exact=True).or_(
            self.page.get_by_role("radio", name="Web", exact=True),
        ), "Web source mode", self.timeout)
        await option.click()
        await field.fill(url)
        self.source_field = field

    async def submit_source(self):
        await self.source_field.press("Enter")

    async def verify_source(self, url):
        # Require the exact source URL on a source link, never a substring or a search result title.
        sources = self.page.get_by_role("region", name="Sources", exact=True).or_(
            self.page.get_by_role("complementary", name="Sources", exact=True),
        )
        deadline = asyncio.get_running_loop().time() + self.timeout / 1000
        while asyncio.get_running_loop().time() < deadline:
            await self.check_account()
            if await sources.filter(visible=True).count() == 1:
                links = await sources.get_by_role("link").filter(visible=True).evaluate_all(
                    "(links) => links.map(link => [link.href, link.textContent.trim()])",
                )
                if sum(href == url and bool(title) for href, title in links) == 1:
                    return True
            await asyncio.sleep(.5)
        return False

    async def rename(self, prefix):
        field = await unique(self.page.get_by_role("textbox", name=re.compile(r"^Notebook title$", re.I)),
                             "Notebook title", self.timeout)
        title = (await field.input_value()).strip()
        if not title.startswith(prefix + "-"):
            await field.fill(f"{prefix}-{title}" if title else prefix)
            await field.press("Enter")

    async def prepare_short(self, prompt):
        studio = self.page.get_by_role("region", name="Studio", exact=True).or_(
            self.page.get_by_role("complementary", name="Studio", exact=True),
        )
        customize = await unique(studio.get_by_role("button", name=re.compile(r"^Customi[sz]e Video Overview$")),
                                 "Customize Video Overview", self.timeout)
        await customize.click()
        panel = await unique(self.page.get_by_role("dialog", name=re.compile(r"Video Overview", re.I)),
                             "Video Overview customization dialog", self.timeout)
        short = await unique(panel.get_by_role("radio", name="Short", exact=True), "Short format", self.timeout)
        await short.check()
        if not await short.is_checked():
            raise JobBlocked("Short format could not be confirmed.")
        topic = await unique(panel.get_by_role("textbox", name=re.compile(r"^Customi[sz]ed topic$", re.I)),
                             "Customised topic", self.timeout)
        await topic.fill(prompt)
        if await topic.input_value() != prompt:
            raise JobBlocked("The interface did not preserve the exact prompt.")
        self.generate_button = await unique(panel.get_by_role("button", name="Generate", exact=True),
                                            "Generate", self.timeout)

    async def submit_generation(self):
        await self.generate_button.click()

    def artifacts(self):
        return self.page.locator(ARTIFACTS).filter(
            has=self.page.get_by_text(VIDEO_LABEL).filter(visible=True),
        ).filter(visible=True)

    async def has_video(self):
        return bool(await self.artifacts().count())

    async def wait_video(self, generating, gate, *, existing_only=False, expected_title=None):
        duration = self.timeout / 1000 if existing_only else self.settings["generation_seconds"]
        deadline = asyncio.get_running_loop().time() + duration
        while asyncio.get_running_loop().time() < deadline:
            if not gate.is_set():
                now = asyncio.get_running_loop().time()
                await gate.wait()
                deadline += asyncio.get_running_loop().time() - now
            await self.check_account(generating=not existing_only)
            if existing_only and expected_title:
                exact = artifact_rows(self.page, expected_title)
                if await exact.count() > 1:
                    raise JobBlocked("Multiple artifacts match the expected title.")
                if await exact.count() == 1:
                    if await exact.get_by_text(VIDEO_FAILED).filter(visible=True).count():
                        raise JobBlocked("Gemini Notebook reported video generation failed.")
                    if await exact.get_by_text(VIDEO_PENDING).filter(visible=True).count():
                        raise JobBlocked("The selected video is still generating.")
                    # The transfer still requires the verified Download action on this row.
                    return expected_title
                await asyncio.sleep(.5)
                continue
            cards = self.artifacts()
            count = await cards.count()
            if count > 1:
                raise JobBlocked("Multiple Video Overview artifacts require manual reconciliation.")
            if count == 1:
                if await cards.get_by_text(VIDEO_FAILED).filter(visible=True).count():
                    raise JobBlocked("Gemini Notebook reported video generation failed.")
                if await cards.get_by_text(VIDEO_PENDING).filter(visible=True).count():
                    generating()
                else:
                    headings = await cards.get_by_role("heading").filter(visible=True).all_text_contents()
                    titles = [title.strip() for title in headings if title.strip() and not VIDEO_LABEL.fullmatch(title.strip())]
                    if len(titles) == 1 and await cards.get_by_role("button", name=re.compile(r"^(Play|Download)(?: video(?: overview)?)?$", re.I)).filter(visible=True).count():
                        return titles[0]
            await asyncio.sleep(.5)
        return None

    async def download(self, title, target):
        current = self.expected_notebook
        if not current or notebook_identity(self.page.url) != current:
            raise JobBlocked("Notebook identity disappeared before download.")
        card = self.artifacts().filter(has=self.page.get_by_role("heading", name=title, exact=True))
        artifact = artifact_rows(self.page, title)
        if not await artifact.count():
            artifact = card
        record_stage(None, "VIDEO_ARTIFACT_RECOGNIZED", strategy="batch_artifact")
        result = await download_video(
            self.page, card, "", title, self.timeout, target=target,
            page_is_expected=lambda page: notebook_identity(page.url) == current,
            download_label=DOWNLOAD_LABEL, menu_label=MENU_LABEL, artifact=artifact,
        )
        if result not in {"video_downloaded", "video_already_present"}:
            raise JobBlocked(f"Download stopped: {result}.")


class LiveBrowser:
    def __init__(self, context, settings, first):
        self.context = context
        self.settings = settings
        self.first = first
        self.page_lock = asyncio.Lock()

    @asynccontextmanager
    async def job_page(self):
        async with self.page_lock:
            page, self.first = self.first, None
            if page is None:
                page = await self.context.new_page()
        try:
            yield NotebookPage(page, self.settings)
        finally:
            async with self.page_lock:
                if not page.is_closed() and len(self.context.pages) == 1:
                    self.first = page
                else:
                    await page.close()


@asynccontextmanager
async def notebook_context(settings):
    cfg = BrowserConfig(settings["navigation_ms"], settings["sign_in_seconds"])
    profile = cfg.profile_path(settings.get("notebook_profile", DEFAULT_NOTEBOOK_PROFILE))
    async with async_playwright() as playwright:
        try:
            profile.mkdir(parents=True, exist_ok=True)
            context = await playwright.chromium.launch_persistent_context(
                profile, channel=settings["browser_channel"], headless=False, chromium_sandbox=True,
                accept_downloads=True, viewport={"width": 1440, "height": 1000}, timeout=cfg.navigation_ms,
            )
        except (OSError, PlaywrightError):
            raise JobBlocked("The selected Notebook browser profile could not open. Close any Chrome window using it and test the profile in Google Connections.") from None
        try:
            yield context
        finally:
            await context.close()


@asynccontextmanager
async def live_session(settings):
    async with notebook_context(settings) as context:
        first = context.pages[0] if context.pages else await context.new_page()
        session_page = NotebookPage(first, settings)
        await session_page.navigate(NOTEBOOK_URL)
        deadline = asyncio.get_running_loop().time() + settings["sign_in_seconds"]
        while urlsplit(first.url).hostname == "accounts.google.com":
            if asyncio.get_running_loop().time() >= deadline:
                raise AccountBlocked("Manual Google sign-in timed out.")
            await asyncio.sleep(.5)
        await session_page.check_account()
        yield LiveBrowser(context, settings, first)
