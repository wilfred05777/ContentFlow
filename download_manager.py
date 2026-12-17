import asyncio
import json
import logging
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.async_api import Error, Locator, Page

from output_paths import checked_output_file, fbe_video_path

LOGGER = logging.getLogger("contentflow.download")
TRANSFER_TIMEOUT_SECONDS = 120
ARTIFACT_ROW = "artifact-library-item"
ACTION_LABEL = re.compile(r"^\s*Download(?:\s+(?:video(?:\s+overview)?|MP4))?\s*$", re.I)
OPTIONS_LABEL = re.compile(r"^\s*(?:More(?:\s+(?:options|actions))?|(?:Video|Artifact)\s+options|Options)\s*$", re.I)
KNOWN_MENU_LABELS = frozenset({
    "share", "rename", "download", "download video", "download video overview", "download mp4",
    "view prompt and sources", "open in new tab", "delete", "downloadable", "download settings",
    "delete download", "remove downloaded file",
})


def artifact_rows(page, title):
    return page.locator(ARTIFACT_ROW).filter(
        has=page.get_by_text(title, exact=isinstance(title, str)).filter(visible=True),
    ).filter(visible=True)


async def artifact_menu_action(page, artifact, timeout_ms, page_is_expected, stages):
    rows = await artifact.count()
    if rows != 1:
        record_stage(stages, "ARTIFACT_OPTIONS_SCOPE_UNVERIFIED", matches=rows)
        return None, rows == 0
    options = artifact.get_by_role("button", name=OPTIONS_LABEL).or_(
        artifact.get_by_role("button").and_(
            artifact.get_by_title(OPTIONS_LABEL).or_(artifact.locator('[aria-haspopup="menu"], [aria-haspopup="true"]')),
        ),
    ).filter(visible=True)
    count = await options.count()
    enabled = count == 1 and await options.is_enabled()
    record_stage(stages, "ARTIFACT_OPTIONS_CONTROL_FOUND", matches=count, enabled=enabled)
    if not enabled:
        return None, count == 0
    items = page.get_by_role("menuitem").filter(visible=True)
    menus = page.get_by_role("menu").filter(visible=True)
    if await items.count() or await menus.count() or not page_is_expected(page):
        record_stage(stages, "ARTIFACT_MENU_ASSOCIATION_UNVERIFIED", reason="existing_menu_or_notebook_changed")
        return None, False
    controlled = await options.get_attribute("aria-controls")
    await options.click(timeout=timeout_ms)
    await items.first.wait_for(state="visible", timeout=timeout_ms)
    if await menus.count() > 1 or not page_is_expected(page) or await artifact.count() != 1:
        record_stage(stages, "ARTIFACT_MENU_ASSOCIATION_UNVERIFIED", reason="menu_or_artifact_changed")
        return None, False
    if not controlled:
        controlled = await options.get_attribute("aria-controls")
    if controlled:
        owner = page.locator(f"[id={json.dumps(controlled, ensure_ascii=False)}]")
        if await owner.count() != 1 or await owner.get_by_role("menuitem").filter(visible=True).count() != await items.count():
            record_stage(stages, "ARTIFACT_MENU_ASSOCIATION_UNVERIFIED", reason="aria_controls_mismatch")
            return None, False
    record_stage(stages, "ARTIFACT_OPTIONS_MENU_OPENED", association="aria-controls" if controlled else "new_menu_items")
    labels = await items.evaluate_all(r"""items => items.map(item =>
        (item.getAttribute('aria-label') || item.textContent.trim() || item.title || '')
          .replace(/\s+/g, ' ').trim().toLowerCase()
    )""")
    record_stage(stages, "MENU_OPTIONS_INSPECTED", labels=[
        label if label in KNOWN_MENU_LABELS else "[unrecognized label]" for label in labels
    ])
    # The accessible name incorporates visible text, aria-label and the title
    # fallback without letting a tooltip override a conflicting action name.
    actions = page.get_by_role("menuitem", name=ACTION_LABEL).filter(visible=True)
    count = await actions.count()
    if count == 0:
        record_stage(stages, "DOWNLOAD_ACTION_NOT_FOUND")
        await page.keyboard.press("Escape")
        await items.first.wait_for(state="hidden", timeout=timeout_ms)
        return None, not await menus.count()
    if count != 1:
        record_stage(stages, "DOWNLOAD_ACTION_AMBIGUOUS", matches=count)
        return None, False
    record_stage(stages, "DOWNLOAD_ACTION_MATCHED")
    if not await actions.is_enabled():
        record_stage(stages, "DOWNLOAD_ACTION_DISABLED")
        return None, False
    return actions, False


def record_stage(stages, stage, **details):
    if stages is not None:
        stages.append({"stage": stage, **details})
    LOGGER.info("%s %s", stage, " ".join(f"{key}={value!r}" for key, value in details.items()))


def is_mp4(path: Path) -> bool:
    """Check that the file has complete MP4 container boxes and nonempty media data."""
    total = path.stat().st_size
    found = set()
    with path.open("rb") as stream:
        while stream.tell() < total:
            start = stream.tell()
            header = stream.read(8)
            if len(header) != 8:
                return False
            length = int.from_bytes(header[:4], "big")
            kind = header[4:]
            header_size = 8
            if length == 1:
                extended = stream.read(8)
                if len(extended) != 8:
                    return False
                length = int.from_bytes(extended, "big")
                header_size = 16
            elif length == 0:
                length = total - start
            if length < header_size or start + length > total:
                return False
            if length > header_size:
                found.add(kind)
            stream.seek(start + length)
    return {b"ftyp", b"moov", b"mdat"} <= found


def has_video_stream(path: Path) -> bool:
    """Container validation is mandatory. Inspect the video track when FFprobe is installed."""
    if existing_result(path) != "video_already_present":
        return False
    probe = shutil.which("ffprobe")
    if not probe:
        return True
    try:
        result = subprocess.run(
            [probe, "-v", "error", "-protocol_whitelist", "file", "-f", "mov", "-select_streams", "v:0",
             "-show_entries", "stream=codec_type,width,height", "-of", "json", str(path.resolve())],
            capture_output=True, timeout=20, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        tracks = json.loads(result.stdout)["streams"]
        return any(t.get("codec_type") == "video" and t.get("width", 0) > 0 and t.get("height", 0) > 0
                   for t in tracks)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return False


def existing_result(target: Path) -> str:
    if target.is_symlink() or not target.is_file():
        return "video_filename_conflict"
    return "video_already_present" if is_mp4(target) else "video_filename_conflict"


async def download_video(
    page: Page, card: Locator | None, sequence: str, title: str, timeout_ms: int, *,
    page_is_expected, download_label, menu_label, target: Path | None = None, stages=None,
    artifact: Locator | None = None, player_fallback=None,
) -> str:
    if not page_is_expected(page):
        return "reference_notebook_unverified"
    if artifact is None and (card is None or await card.count() != 1):
        record_stage(stages, "DOWNLOAD_SCOPE_UNVERIFIED")
        return "video_download_control_unverified"
    if target is None:
        target = fbe_video_path(sequence, title)
    target = checked_output_file(target, live=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    lock = target.with_suffix(".lock")
    try:
        lock.touch(exist_ok=False)
    except FileExistsError:
        record_stage(stages, "OUTPUT_LOCKED")
        return "video_download_busy"
    operation = "download_control_lookup"
    try:
        if target.exists() or target.is_symlink():
            result = existing_result(target)
            record_stage(stages, "EXISTING_OUTPUT_CHECKED", outcome=result)
            return result
        actions = None
        scope = card
        if artifact is not None:
            operation = "artifact_menu"
            record_stage(stages, "DOWNLOAD_STRATEGY_ATTEMPTED", strategy="artifact_menu", fallback=False)
            actions, can_fallback = await artifact_menu_action(page, artifact, timeout_ms, page_is_expected, stages)
            if actions is not None:
                scope = artifact
                record_stage(stages, "DOWNLOAD_STRATEGY_SELECTED", strategy="artifact_menu", fallback=False)
            elif not can_fallback or not page_is_expected(page):
                return "video_download_control_unverified"
        if actions is None:
            operation = "player_control_lookup"
            if artifact is not None:
                record_stage(stages, "DOWNLOAD_STRATEGY_ATTEMPTED",
                             strategy="player" if player_fallback is not None else "legacy_artifact_controls",
                             fallback=True)
            if player_fallback is not None:
                scope = await player_fallback()
            if scope is None or await scope.count() != 1:
                record_stage(stages, "DOWNLOAD_FALLBACK_UNVERIFIED")
                return "video_download_control_unverified"
            if artifact is not None:
                record_stage(stages, "DOWNLOAD_STRATEGY_SELECTED",
                             strategy="player" if player_fallback is not None else "legacy_artifact_controls",
                             fallback=True)
            actions = await scoped_download_action(page, scope, download_label, menu_label, timeout_ms, page_is_expected)
            if actions is None:
                return "video_download_control_unverified"
        count = await actions.count()
        enabled = count == 1 and await actions.is_enabled()
        record_stage(stages, "DOWNLOAD_CONTROL_CHECKED", matches=count, enabled=enabled)
        if not enabled or await scope.count() != 1 or not page_is_expected(page):
            return "video_download_control_unverified"
        if artifact is not None:
            record_stage(stages, "DOWNLOAD_ACTION_VERIFIED")
        operation = "download_control_click"
        async with page.expect_download(timeout=timeout_ms) as pending:
            record_stage(stages, "DOWNLOAD_LISTENER_REGISTERED")
            await actions.click(timeout=timeout_ms)
            record_stage(stages, "DOWNLOAD_ACTION_CLICKED")
            operation = "download_event"
        download = await pending.value
        record_stage(stages, "DOWNLOAD_EVENT_RECEIVED")
        operation = "browser_transfer"
        failure = await asyncio.wait_for(download.failure(), TRANSFER_TIMEOUT_SECONDS)
        if failure is not None:
            record_stage(stages, "DOWNLOAD_TRANSFER_FAILED",
                         reason="canceled" if failure == "canceled" else "browser_reported_failure")
            return "video_download_failed"
        record_stage(stages, "DOWNLOAD_COMPLETED")
        operation = "staging_file"
        with TemporaryDirectory(prefix=".video-", dir=target.parent) as directory:
            partial = Path(directory) / "video.part"
            await asyncio.wait_for(download.save_as(partial), TRANSFER_TIMEOUT_SECONDS)
            record_stage(stages, "TEMPORARY_FILE_SAVED", bytes=partial.stat().st_size)
            operation = "mp4_validation"
            if not is_mp4(partial):
                record_stage(stages, "MP4_INVALID")
                return "video_download_invalid"
            record_stage(stages, "MP4_VALIDATED")
            operation = "permanent_file_publish"
            try:
                target.hardlink_to(partial)
            except FileExistsError:
                result = existing_result(target)
                record_stage(stages, "OUTPUT_COLLISION", outcome=result)
                return result
            record_stage(stages, "FILE_SAVED", filename=target.name, bytes=target.stat().st_size)
        return "video_downloaded"
    except (Error, TimeoutError, OSError) as error:
        record_stage(stages, "DOWNLOAD_STAGE_FAILED", operation=operation, error=type(error).__name__,
                     errno=getattr(error, "errno", None))
        return "closed" if page.is_closed() else "video_download_failed"
    finally:
        lock.unlink()


async def scoped_download_action(page, card, download_label, menu_label, timeout_ms, page_is_expected):
    actions = card.get_by_role("button", name=download_label).or_(
        card.get_by_role("link", name=download_label),
    ).filter(visible=True)
    menu = card.get_by_role("button", name=menu_label).filter(visible=True)
    if not await actions.count() and not await menu.count():
        await actions.or_(menu).first.wait_for(state="visible", timeout=timeout_ms)
    if await actions.count() == 0:
        visible_menus = page.get_by_role("menu").filter(visible=True)
        menu_count = await menu.count()
        menu_enabled = menu_count == 1 and await menu.is_enabled()
        open_menus = await visible_menus.count()
        if not menu_enabled or open_menus or not page_is_expected(page):
            return None
        await menu.click(timeout=timeout_ms)
        actions = visible_menus.get_by_role("menuitem", name=download_label).filter(visible=True)
        await actions.first.wait_for(state="visible", timeout=timeout_ms)
    return actions
