import asyncio
import re
from pathlib import Path
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from playwright.async_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError, async_playwright

from batch_manager import AccountBlocked, JobBlocked, ControlFailure
from browser_worker import CREATE_NAME, NOTEBOOK_LIMIT, SIGN_IN_NAME, interface_state
from config import NOTEBOOK_HOSTS, NOTEBOOK_URL, BrowserConfig
from download_manager import artifact_rows, download_video, record_stage
from video_inspection import DOWNLOAD_LABEL, MENU_LABEL, VIDEO_LABEL, VIDEO_LIMIT

NOTEBOOK_PATH = re.compile(r"/notebook/[0-9a-f-]+/?", re.I)
RESTRICTION = re.compile(r"access denied|your account (?:does not have access|is restricted)|verify (?:that )?you.re human", re.I)
ARTIFACTS = "artifact-library-item, :is(article, [role=article], li, [role=listitem], [role=row]):not(artifact-library-item *)"
VIDEO_FAILED = re.compile(r"generation failed|failed to generate", re.I)
VIDEO_PENDING = re.compile(r"^(Generating|Processing|In progress|Queued)", re.I)


ACCOUNT_NAME = re.compile(r"^Google Account(?:\s|:)", re.I)
EMAIL_ADDRESS = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


async def visible_account(page, timeout=None):
    control = page.get_by_role("button", name=ACCOUNT_NAME).or_(
        page.get_by_role("link", name=ACCOUNT_NAME)).filter(visible=True)
    if timeout:
        try:
            await control.first.wait_for(state="visible", timeout=timeout)
        except PlaywrightTimeoutError:
            return None
    if await control.count() != 1:
        return None
    label = await control.get_attribute("aria-label") or await control.get_attribute("title") or ""
    matches = EMAIL_ADDRESS.findall(label)
    return matches[0].casefold() if len(matches) == 1 else None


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
        approved = self.settings.get("verified_account")
        if approved and urlsplit(self.page.url).scheme != "https":
            raise AccountBlocked("Notebook identity requires a secure Google page.")
        if approved:
            observed = await visible_account(self.page, min(self.timeout, 8000))
            if not observed or observed != approved.casefold():
                raise AccountBlocked(
                    f"Notebook account missing or different. Expected {approved}. "
                    f"Observed {observed or 'no verifiable email'}. "
                    "Use Switch Google Account and verify the approved account."
                )
        if (creating or approved) and await self.page.get_by_text(NOTEBOOK_LIMIT).filter(visible=True).count():
            raise AccountBlocked("Notebook capacity reached for this account. Review capacity in Gemini Notebook before retrying.")
        if generating or approved:
            from availability import LIMITS
            notices = self.page.get_by_text(re.compile("|".join(LIMITS.values()), re.I)).filter(visible=True)
            if await notices.count():
                if self.settings.get("_restrict"):
                    self.settings["_restrict"](await notices.first.inner_text(timeout=self.timeout))
                if generating or creating:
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

    async def source_step(self, operation, url, route=None):
        # Use the same state machine as the Companion, alongside Playwright identity checks.
        await self.check_account()
        script = Path(__file__).with_name("chrome_extension").joinpath("notebook.js").read_text(encoding="utf-8-sig")
        command = dict(operation=operation, email=self.settings["verified_account"],
                       args=dict(source=url, url=notebook_url(self.page.url), route=route))
        result = await asyncio.wait_for(self.page.evaluate(
            "command => { " + script + "\nreturn notebookStep({...command,deadline:Date.now()+26500}); }", command), 30)
        if result.get("error"):
            code = result["error"]
            if code in {"quota","weekly","general","capacity","mismatch","restricted","closed"}:
                from companion_execution import ERRORS
                if result.get("limit") and self.settings.get("_restrict"):
                    self.settings["_restrict"](result["limit"])
                raise AccountBlocked(ERRORS[code])
            raise ControlFailure(operation, code, result.get("candidates",0), result.get("phase","locating"))
        return result["value"]

    async def prepare_source(self, url):
        self.source_url = url
        self.source_route = await self.source_step("prepareSource", url)
        return self.source_route

    async def submit_source(self):
        await self.source_step("submitSource", self.source_url, self.source_route)

    async def verify_source(self, url):
        return await self.source_step("verifySource", url) == "verified"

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
        customize = await unique(studio.get_by_role("button", name=re.compile(r"^(?:Customi[sz]e|Edit) Video Overview$", re.I)),
                                 "Customize Video Overview", self.timeout)
        await customize.click()
        panel = await unique(self.page.get_by_role("dialog", name=re.compile(r"Video Overview", re.I)),
                             "Video Overview customization dialog", self.timeout)
        short = await unique(panel.get_by_role("radio", name="Short", exact=True), "Short format", self.timeout)
        await short.check()
        if not await short.is_checked():
            raise JobBlocked("Short format could not be confirmed.")
        topic = await unique(panel.get_by_role("textbox", name=re.compile(r"^(?:Customi[sz]ed topic|Custom instructions|What should the AI hosts focus on.*)$", re.I)),
                             "Customised topic", self.timeout)
        await topic.fill(prompt)
        if await topic.input_value() != prompt:
            raise JobBlocked("The interface did not preserve the exact prompt.")
        action = "Generate later" if self.settings.get("generate_later") else "Generate"
        self.generate_button = await unique(panel.get_by_role("button", name=action, exact=True), action, self.timeout)
        self.customization = (short, topic, prompt)

    async def submit_generation(self):
        short, topic, prompt = self.customization
        if not await short.is_checked() or await topic.input_value() != prompt or await self.has_video():
            raise JobBlocked("Short, prompt or artifact changed. Inspect this notebook before continuing.")
        await self.generate_button.click(timeout=self.timeout)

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
            await self.check_account()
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
        await self.check_account()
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
    if not settings.get("notebook_profile"):
        raise AccountBlocked("Select a dedicated Notebook profile before opening Chrome.")
    profile = cfg.profile_path(settings["notebook_profile"])
    if settings.get("verified_account") and not profile.is_dir():
        raise AccountBlocked("The approved profile is unavailable. Open and verify it again.")
    async with async_playwright() as playwright:
        try:
            if not settings.get("verified_account"):
                profile.mkdir(parents=True, exist_ok=True)
            context = await playwright.chromium.launch_persistent_context(
                profile, channel=settings["browser_channel"], headless=False, chromium_sandbox=True,
                accept_downloads=True, viewport={"width": 1440, "height": 1000}, timeout=cfg.navigation_ms,
            )
        except (OSError, PlaywrightError):
            raise JobBlocked("The selected Notebook browser profile could not open. Close other windows using it and verify the profile in step 3.") from None
        try:
            yield context
        finally:
            await context.close()


@asynccontextmanager
async def live_session(settings):
    if not settings.get("verified_account") or not settings.get("notebook_profile"):
        raise AccountBlocked("Verify the approved Notebook profile before execution.")
    async with notebook_context(settings) as context:
        first = context.pages[0] if context.pages else await context.new_page()
        session_page = NotebookPage(first, settings)
        await session_page.navigate(NOTEBOOK_URL)
        if not session_page.home.fullmatch(first.url):
            raise AccountBlocked("Open the dedicated Notebook browser, sign in and verify the account again.")
        await session_page.check_account()
        deadline = asyncio.get_running_loop().time() + settings["navigation_ms"] / 1000
        while True:
            state = await interface_state(first)
            if state in {"ready", "authenticated_homepage", "VIDEO_QUOTA_REACHED"}:
                break
            if state != "unknown" or asyncio.get_running_loop().time() >= deadline:
                await session_page.check_account()
                raise AccountBlocked("Notebook homepage could not be verified. Test the dedicated profile again.")
            await asyncio.sleep(.25)
        await session_page.check_account()
        yield LiveBrowser(context, settings, first)
