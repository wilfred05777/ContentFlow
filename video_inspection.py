import asyncio
import logging
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from playwright.async_api import Error, Locator, Page

from config import (
    FBE_REFERENCE_PATH,
    FBE_REFERENCE_SEQUENCE,
    FBE_REFERENCE_VIDEO_TITLE,
    NOTEBOOK_HOSTS,
    BrowserConfig,
)
from download_manager import artifact_rows, download_video, record_stage
from output_paths import fbe_video_path

LOGGER = logging.getLogger("contentflow.video")
VIDEO_LABEL = re.compile(r"^Video Overview$", re.I)
REFERENCE_ARTIFACT_TITLE = re.compile(
    r"^\s*(?:01\s*[-–—]\s*FBE\s*[-–—]\s*)?"
    + re.escape(FBE_REFERENCE_VIDEO_TITLE.split("- ", 1)[1]) + r"\s*$",
)
DOWNLOAD_LABEL = re.compile(r"^Download(?: video(?: overview)?)?$", re.I)
MENU_LABEL = re.compile(r"^(?:More options|More actions|Video options)$", re.I)
PLAY_LABEL = re.compile(r"^Play(?: video(?: overview)?)?$", re.I)
VIDEO_LIMIT = re.compile(
    r"\b(?:video (?:overview|generation) (?:quota|limit) (?:has been )?reached"
    r"|(?:reached|exceeded) (?:your|the) (?:daily )?(?:limit|quota) for (?:video overviews|video generation))\b",
    re.I,
)


@dataclass(frozen=True)
class Video:
    status: str
    title: str | None = None


def is_reference_page(page: Page) -> bool:
    url = urlsplit(page.url)
    return (
        url.scheme == "https" and url.hostname in NOTEBOOK_HOSTS
        and url.path.rstrip("/") == FBE_REFERENCE_PATH
    )


def reference_title_attribute(page: Page) -> Locator:
    return page.locator(f'[title="{FBE_REFERENCE_VIDEO_TITLE}"]').filter(visible=True)


def reference_studio(page: Page) -> Locator:
    return page.get_by_text("Studio", exact=True).filter(visible=True)


def reference_generation_tile(page: Page) -> Locator:
    return page.get_by_role("button", name=VIDEO_LABEL).filter(visible=True)


async def reference_notebook_state(page: Page) -> str:
    url = urlsplit(page.url)
    if url.scheme == "https" and url.hostname == "accounts.google.com":
        return "authentication_required"
    if not is_reference_page(page):
        return "reference_notebook_unverified"
    # The Studio heading can appear while the application is still hydrating.
    # The expected artifact itself also proves readiness when the generation tile is absent.
    if await reference_studio(page).count() and (
        await page.get_by_text(VIDEO_LABEL).filter(visible=True).count()
        or await reference_generation_tile(page).count()
    ):
        return "notebook_ready"
    if (await page.get_by_text(FBE_REFERENCE_VIDEO_TITLE, exact=True).filter(visible=True).count()
            or await reference_title_attribute(page).count()
            or await page.get_by_role("button", name=FBE_REFERENCE_VIDEO_TITLE, exact=True).filter(visible=True).count()):
        return "notebook_ready"
    return "notebook_loading"


async def read_video(page: Page) -> Video:
    if await page.get_by_text(VIDEO_LIMIT).filter(visible=True).count():
        return Video("VIDEO_QUOTA_REACHED")
    exact_title = page.get_by_text(FBE_REFERENCE_VIDEO_TITLE, exact=True).filter(visible=True)
    titles = await exact_title.all_text_contents()
    if len(titles) > 1:
        return Video("video_ambiguous")
    if titles:
        # The owner verified this named artifact is completed. Never open the generation tile.
        return Video("video_ready", titles[0].strip())
    # A titled control can expose the artifact through accessibility without rendering text.
    named_controls = await page.get_by_role(
        "button", name=FBE_REFERENCE_VIDEO_TITLE, exact=True,
    ).filter(visible=True).count()
    if named_controls > 1:
        return Video("video_ambiguous")
    if named_controls == 1:
        return Video("video_ready", FBE_REFERENCE_VIDEO_TITLE)
    titled = reference_title_attribute(page)
    count = await titled.count()
    if count == 1:
        return Video("video_ready", (await titled.get_attribute("title")).strip())
    if count > 1:
        return Video("video_ambiguous")
    rows = artifact_rows(page, REFERENCE_ARTIFACT_TITLE)
    row_count = await rows.count()
    if row_count > 1:
        return Video("video_ambiguous")
    if row_count == 1:
        values = await rows.get_by_text(REFERENCE_ARTIFACT_TITLE).filter(visible=True).all_text_contents()
        if len(values) == 1:
            return Video("video_ready", values[0].strip())
    # Match a video type marker inside an artifact container, independently of its title.
    cards = page.locator("article, [role=article], li, [role=listitem], [role=row]").filter(
        has=page.get_by_text(VIDEO_LABEL).filter(visible=True),
    ).filter(visible=True)
    candidates = await cards.all()
    if len(candidates) > 1:
        return Video("video_ambiguous")
    if not candidates:
        return Video("video_unrecognized")

    card = candidates[0]
    titles = await card.get_by_role("heading").filter(visible=True).all_text_contents()
    titles = [title.strip() for title in titles if title.strip() and not VIDEO_LABEL.fullmatch(title.strip())]
    title = titles[0] if len(titles) == 1 else None
    for pattern, status in (
        (r"\b(?:failed to generate|generation failed|couldn.t generate)\b", "video_failed"),
        (r"\b(?:generating|in progress|queued|processing)\b", "video_pending"),
    ):
        if await card.get_by_text(re.compile(pattern, re.I)).filter(visible=True).count():
            return Video(status, title)

    if not title:
        return Video("video_title_unverified")
    for role, label in (("button", PLAY_LABEL), ("button", DOWNLOAD_LABEL), ("link", DOWNLOAD_LABEL)):
        control = card.get_by_role(role, name=label).filter(visible=True)
        if await control.count() == 1 and await control.is_enabled():
            return Video("video_ready", title)
    return Video("video_status_unverified", title)


def reference_opener(page: Page) -> Locator:
    titled_control = page.get_by_role("button", name=FBE_REFERENCE_VIDEO_TITLE, exact=True)
    title = page.get_by_text(FBE_REFERENCE_VIDEO_TITLE, exact=True).or_(reference_title_attribute(page))
    buttons = page.get_by_role("button")
    return titled_control.or_(buttons.filter(has=title)).or_(
        buttons.and_(reference_title_attribute(page)),
    ).filter(visible=True)


async def open_reference_player(page: Page, timeout_ms: int, *, stages=None) -> Locator | None:
    opener = reference_opener(page)
    if not is_reference_page(page) or await opener.count() != 1 or not await opener.is_enabled():
        return None
    title = page.get_by_text(FBE_REFERENCE_VIDEO_TITLE, exact=True).or_(reference_title_attribute(page))
    player = page.get_by_role("dialog", name=FBE_REFERENCE_VIDEO_TITLE, exact=True).or_(
        page.get_by_role("dialog").filter(has=title.filter(visible=True)),
    ).or_(page.get_by_role("region", name=FBE_REFERENCE_VIDEO_TITLE, exact=True)).filter(visible=True)
    operation = "artifact_click"
    try:
        await opener.click(timeout=timeout_ms)
        record_stage(stages, "ARTIFACT_CLICKED")
        operation = "player_lookup"
        await player.first.wait_for(state="visible", timeout=timeout_ms)
    except Error as error:
        record_stage(stages, "PLAYER_STAGE_FAILED", operation=operation, error=type(error).__name__)
        return None
    count = await player.count()
    if not is_reference_page(page) or count != 1:
        record_stage(stages, "PLAYER_UNVERIFIED", matches=count)
        return None
    record_stage(stages, "PLAYER_OPENED")
    return player


async def observe_reference_video(page: Page, config: BrowserConfig, *, download_approved: bool,
                                  on_download=None, target_for_title=None, stages=None) -> str:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + config.sign_in_seconds
    state = "reference_notebook_unverified"
    ready = False
    video = Video("video_unrecognized")
    while not page.is_closed():
        remaining = deadline - loop.time()
        if remaining <= 0:
            break
        try:
            async with asyncio.timeout(remaining):
                previous = state
                state = await reference_notebook_state(page)
                if state == "authentication_required" and previous != state:
                    LOGGER.info("Sign in manually, then return to the reference notebook in the same tab.")
                if state == "notebook_ready":
                    if not ready:
                        LOGGER.info("Reference notebook artifact interface is ready.")
                        ready = True
                    video = await read_video(page)
                    if video.status in {"video_ready", "video_failed", "video_ambiguous", "VIDEO_QUOTA_REACHED"}:
                        break
                    if video.status == "video_pending" and not download_approved:
                        break
        except TimeoutError:
            break
        except Error:
            if page.is_closed():
                return "closed"
            raise
        await asyncio.sleep(min(0.5, max(0, deadline - loop.time())))

    if page.is_closed():
        return "closed"
    if not is_reference_page(page):
        return "sign_in_timeout" if state == "authentication_required" else "reference_notebook_unverified"
    if state != "notebook_ready":
        return "notebook_loading_timeout"
    LOGGER.info("Video status=%s title=%r", video.status, video.title)
    if video.status == "video_ready":
        if not video.title or not REFERENCE_ARTIFACT_TITLE.fullmatch(" ".join(video.title.split())):
            return "reference_video_unverified"
        record_stage(stages, "VIDEO_ARTIFACT_RECOGNIZED")
        record_stage(stages, "VIDEO_TITLE_EXTRACTED", title=video.title)
        artifact = artifact_rows(page, REFERENCE_ARTIFACT_TITLE)
        if await artifact.count():
            if not download_approved:
                return video.status
            return await download_reference(page, config, video.title, artifact, stages, target_for_title, on_download)
        opener = reference_opener(page)
        count = await opener.count()
        enabled = count == 1 and await opener.is_enabled()
        record_stage(stages, "ARTIFACT_OPENER_CHECKED", matches=count, enabled=enabled)
        if not enabled:
            return "video_opener_unverified"
        if not download_approved:
            return video.status
        return await download_reference(page, config, video.title, artifact, stages, target_for_title, on_download)
    return video.status


async def download_reference(page, config, title, artifact, stages, target_for_title, on_download):
    record_stage(stages, "OUTPUT_RESOLUTION_STARTED")
    target = (target_for_title(title) if target_for_title is not None
              else fbe_video_path(FBE_REFERENCE_SEQUENCE, title))

    async def open_player():
        return await open_reference_player(page, config.navigation_ms, stages=stages)

    outcome = await download_video(
        page, None, FBE_REFERENCE_SEQUENCE, title, config.navigation_ms, target=target,
        page_is_expected=is_reference_page, download_label=DOWNLOAD_LABEL, menu_label=MENU_LABEL,
        stages=stages, artifact=artifact, player_fallback=open_player,
    )
    if on_download is not None and outcome in {"video_downloaded", "video_already_present"}:
        record_stage(stages, "DATABASE_REGISTRATION_STARTED")
        on_download(title, target)
        record_stage(stages, "SQLITE_RECORD_CREATED")
    return outcome
