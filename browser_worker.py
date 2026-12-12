import asyncio
import logging
import re
from dataclasses import replace
from urllib.parse import urlsplit
from pathlib import Path

from playwright.async_api import Error, Page, TimeoutError as PlaywrightTimeoutError, async_playwright

from config import FBE_REFERENCE_URL, NOTEBOOK_HOSTS, NOTEBOOK_URL, BrowserConfig
from video_inspection import VIDEO_LIMIT, observe_reference_video
from locator_diagnostics import save_locator_report, write_locator_report
from download_manager import record_stage

LOGGER = logging.getLogger("contentflow.browser")
CREATE_NAME = re.compile(r"^(?:create (?:a |new )?notebook|create new|new notebook)\s*\+?$", re.I)
SIGN_IN_NAME = re.compile(r"^(?:sign in|log in|try notebooklm|try gemini notebook)$", re.I)
HOME_NAME = re.compile(r"^(?:my|your|recent) notebooks$", re.I)
NOTEBOOK_LIMIT = re.compile(r"\byou have reached the maximum number of notebooks\b", re.I)


async def interface_state(page: Page) -> str:
    url = urlsplit(page.url)
    if url.scheme != "https":
        return "unknown"
    if url.hostname == "accounts.google.com":
        return "sign_in"
    if url.hostname not in NOTEBOOK_HOSTS:
        return "unknown"

    if await page.get_by_text(NOTEBOOK_LIMIT).filter(visible=True).count():
        LOGGER.info("Notebook capacity reached. Pause new notebook creation.")
        return "NOTEBOOK_LIMIT_REACHED"
    if await page.get_by_text(VIDEO_LIMIT).filter(visible=True).count():
        LOGGER.info("Video generation quota reached. Pause video submissions.")
        return "VIDEO_QUOTA_REACHED"

    # Report only the observed locator type and count. Page content may be private.
    for role in ("button", "link"):
        matches = await page.get_by_role(role, name=CREATE_NAME).filter(visible=True).all()
        if matches:
            LOGGER.info("Create notebook locator matches role=%s count=%d", role, len(matches))
            return "ready" if len(matches) == 1 else "ambiguous"
    if await page.get_by_role("heading", name=HOME_NAME).filter(visible=True).count():
        return "authenticated_homepage"
    for role in ("link", "button"):
        if await page.get_by_role(role, name=SIGN_IN_NAME).filter(visible=True).count():
            return "sign_in"
    return "unknown"


async def observe_interface(page: Page, config: BrowserConfig) -> str:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + config.sign_in_seconds
    last_known_state = "unknown"
    while not page.is_closed():
        remaining = deadline - loop.time()
        if remaining <= 0:
            break
        try:
            state = await asyncio.wait_for(interface_state(page), remaining)
        except TimeoutError:
            break
        except Error:
            if page.is_closed():
                return "closed"
            raise
        if state in {"ready", "ambiguous", "NOTEBOOK_LIMIT_REACHED", "VIDEO_QUOTA_REACHED"}:
            return state
        if state == "sign_in" and last_known_state != "sign_in":
            LOGGER.info("Sign-in required. Continue manually in the dedicated Chrome window.")
        if state == "authenticated_homepage" and last_known_state != state:
            LOGGER.info("Authenticated notebook homepage detected. Waiting for the Create notebook control.")
        if state != "unknown":
            last_known_state = state
        # Sample across possible redirects and client-side rendering until the deadline.
        await asyncio.sleep(min(0.5, max(0, deadline - loop.time())))
    if page.is_closed():
        return "closed"
    if last_known_state == "authenticated_homepage":
        return last_known_state
    return "sign_in_timeout" if last_known_state == "sign_in" else "interface_timeout"


async def probe(config: BrowserConfig, *, existing_video: bool = False, download_approved: bool = False,
                diagnostic: Path | None = None, on_download=None, target_for_title=None, stages=None) -> str:
    if download_approved and not existing_video:
        raise ValueError("Download approval requires existing-video mode.")

    def failed(outcome):
        if stages is not None:
            record_stage(stages, "BROWSER_STAGE_FAILED", outcome=outcome)
        if diagnostic is not None:
            write_locator_report(diagnostic, {"outcome": outcome, "reference_page": False})
        return outcome

    profile = config.profile_path()
    profile.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as playwright:
        try:
            viewport = {"viewport": {"width": 1440, "height": 1000}} if existing_video else {}
            context = await playwright.chromium.launch_persistent_context(
                profile, channel="chrome", headless=False, accept_downloads=download_approved, chromium_sandbox=True,
                timeout=config.navigation_ms, **viewport,
            )
        except PlaywrightTimeoutError:
            LOGGER.error("Secure Chrome launch timed out after %d ms.", config.navigation_ms)
            return failed("launch_error")
        except Error as error:
            LOGGER.error("Secure Chrome launch failed (%s).", type(error).__name__)
            return failed("launch_error")
        try:
            LOGGER.info("Dedicated Chrome window launched.")
            if stages is not None:
                record_stage(stages, "SECURE_BROWSER_STARTED", downloads_enabled=download_approved)
            page = context.pages[0] if context.pages else await context.new_page()
            try:
                url = FBE_REFERENCE_URL if existing_video else NOTEBOOK_URL
                response = await page.goto(url, wait_until="domcontentloaded", timeout=config.navigation_ms)
            except Error as error:
                if page.is_closed():
                    return failed("closed")
                code = re.search(r"net::ERR_[A-Z0-9_]+", str(error))
                LOGGER.warning("Notebook navigation failed (%s).", code.group(0) if code else type(error).__name__)
                return failed("navigation_error")
            if response and response.status >= 400:
                LOGGER.warning("Notebook navigation returned HTTP %d.", response.status)
                return failed("http_error")
            if existing_video:
                if diagnostic is not None and not download_approved:
                    return await save_locator_report(page, config, diagnostic)
                outcome = await observe_reference_video(page, config, download_approved=download_approved,
                                                        on_download=on_download, target_for_title=target_for_title,
                                                        stages=stages)
                if diagnostic is not None and outcome not in {"video_downloaded", "video_already_present"}:
                    await save_locator_report(page, replace(config, sign_in_seconds=3), diagnostic,
                                              probe_outcome=outcome)
                return outcome
            return await observe_interface(page, config)
        finally:
            await context.close()
