import asyncio
import json
from unittest.mock import AsyncMock, MagicMock

import pytest

import config
import video_inspection
from download_manager import ACTION_LABEL, artifact_menu_action, download_video, is_mp4
from output_paths import fbe_video_path
from locator_diagnostics import save_locator_report


def test_reference_download_is_registered_and_available_to_live_dashboard(tmp_path, monkeypatch):
    import dashboard
    import main
    from job_store import JobStore

    monkeypatch.setattr(config, "ROOT", tmp_path)
    db = tmp_path / "contentflow.db"
    monkeypatch.setattr(main, "LIVE_DB", db)
    title = config.FBE_REFERENCE_VIDEO_TITLE
    path = fbe_video_path("01", title)
    path.write_bytes(MP4)
    main.record_download(title, path)
    main.record_download(title, path)

    store = JobStore(db)
    job, = store.jobs(1)
    assert job["notebook_url"] == config.FBE_REFERENCE_URL
    assert job["video_title"] == title
    assert job["file_size"] == len(MP4)
    assert len(store.rows("SELECT id FROM events WHERE job_id=?", (job["id"],))) == 1

    app = dashboard.create_app(db, live=True)
    app.state.store = store
    state = next(route.endpoint for route in app.routes if route.path == "/api/state")
    fetch = next(route.endpoint for route in app.routes if route.path == "/api/downloads/{job_id}")
    visible_job, = state()["downloads"]
    assert visible_job["id"] == job["id"]
    response = fetch(job["id"])
    assert response.filename == path.name
    assert response.media_type == "video/mp4"
    assert response.path == path


def box(kind, data):
    return (len(data) + 8).to_bytes(4, "big") + kind + data


MP4 = box(b"ftyp", b"isom") + box(b"moov", b"index") + box(b"mdat", b"video")


def locator(count=0):
    control = MagicMock()
    control.count = AsyncMock(return_value=count)
    control.is_enabled = AsyncMock(return_value=True)
    control.all_text_contents = AsyncMock(return_value=[])
    control.get_attribute = AsyncMock(return_value=config.FBE_REFERENCE_VIDEO_TITLE)
    control.filter.return_value = control
    control.click = AsyncMock()
    return control


@pytest.mark.parametrize(
    "card_count, marker, title, playable, expected",
    [
        (0, "", "", False, "video_unrecognized"),
        (2, "", "", False, "video_ambiguous"),
        (1, "Generating", "", False, "video_pending"),
        (1, "Generation failed", "", False, "video_failed"),
        (1, "", "", True, "video_title_unverified"),
        (1, "", "Sales funnels", False, "video_status_unverified"),
        (1, "", "Sales funnels", True, "video_ready"),
    ],
)
def test_video_detection(card_count, marker, title, playable, expected):
    card = locator(1)
    heading = locator()
    heading.all_text_contents = AsyncMock(return_value=[title] if title else [])
    card.get_by_text.side_effect = lambda pattern: locator(int(bool(pattern.search(marker))))
    card.get_by_role.side_effect = lambda role, **kwargs: (
        heading if role == "heading" else locator(int(playable and bool(kwargs["name"].search("Play"))))
    )
    page = MagicMock()
    page.get_by_role.return_value = locator()
    page.get_by_text.side_effect = lambda pattern, **kwargs: locator(
        int(bool(pattern.search(marker))) if hasattr(pattern, "search") else 0
    )
    cards = locator(card_count)
    cards.all = AsyncMock(return_value=[card] * card_count)
    page.locator.side_effect = lambda selector: (
        locator() if selector.startswith("[title=") or selector == "artifact-library-item" else cards
    )
    video = asyncio.run(video_inspection.read_video(page))
    assert video.status == expected
    if expected in {"video_ready", "video_status_unverified"}:
        assert video.title == title


def test_observation_never_downloads(monkeypatch):
    page = MagicMock(url=config.FBE_REFERENCE_URL)
    page.is_closed.return_value = False
    page.get_by_text.return_value = locator(1)
    page.locator.return_value = locator()
    monkeypatch.setattr(video_inspection, "read_video", AsyncMock(
        return_value=video_inspection.Video("video_ready", config.FBE_REFERENCE_VIDEO_TITLE),
    ))
    opener = locator(1)
    monkeypatch.setattr(video_inspection, "reference_opener", lambda page: opener)
    download = AsyncMock()
    monkeypatch.setattr(video_inspection, "download_video", download)
    outcome = asyncio.run(video_inspection.observe_reference_video(
        page, config.BrowserConfig(), download_approved=False,
    ))
    assert outcome == "video_ready"
    opener.click.assert_not_awaited()
    download.assert_not_awaited()


@pytest.mark.parametrize("visible_title", [True, False])
def test_verified_artifact_is_opened_by_title_and_download_scoped_to_player(tmp_path, monkeypatch, visible_title):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    title = config.FBE_REFERENCE_VIDEO_TITLE
    page = MagicMock(url=config.FBE_REFERENCE_URL)
    page.is_closed.return_value = False
    page.locator.return_value = locator()
    title_text = locator(1)
    title_text.all_text_contents.return_value = [title] if visible_title else []
    artifact = locator(1)
    generation = locator(1)
    player = locator(1)
    player.first.wait_for = AsyncMock()
    artifact.or_.return_value = artifact
    player.or_.return_value = player
    page.get_by_text.side_effect = lambda name, **kwargs: title_text if name == title else locator()
    page.get_by_role.side_effect = lambda role, name=None, **kwargs: (
        player if role in {"dialog", "region"} else artifact if name == title else generation
    )
    async def mock_download(*args, player_fallback, **kwargs):
        assert await player_fallback() is player
        return "video_downloaded"

    download = AsyncMock(side_effect=mock_download)
    monkeypatch.setattr(video_inspection, "download_video", download)

    async def run():
        settings = config.BrowserConfig()
        assert await video_inspection.observe_reference_video(page, settings, download_approved=False) == "video_ready"
        artifact.click.assert_not_awaited()
        download.assert_not_awaited()
        assert await video_inspection.observe_reference_video(page, settings, download_approved=True) == "video_downloaded"

    asyncio.run(run())
    artifact.click.assert_awaited_once()
    generation.click.assert_not_awaited()
    assert download.await_args.args[1:4] == (None, "01", title)


@pytest.mark.parametrize(
    "title, opener_count, expected",
    [
        ("Other video", 1, "reference_video_unverified"),
        (config.FBE_REFERENCE_VIDEO_TITLE, 0, "video_opener_unverified"),
        (config.FBE_REFERENCE_VIDEO_TITLE, 2, "video_opener_unverified"),
    ],
)
def test_probe_never_opens_an_unverified_artifact(monkeypatch, title, opener_count, expected):
    page = MagicMock(url=config.FBE_REFERENCE_URL)
    page.is_closed.return_value = False
    page.get_by_text.return_value = locator(1)
    page.locator.return_value = locator()
    opener = locator(opener_count)
    monkeypatch.setattr(video_inspection, "reference_opener", lambda page: opener)
    monkeypatch.setattr(video_inspection, "read_video", AsyncMock(
        return_value=video_inspection.Video("video_ready", title),
    ))
    outcome = asyncio.run(video_inspection.observe_reference_video(
        page, config.BrowserConfig(), download_approved=True,
    ))
    assert outcome == expected
    opener.click.assert_not_awaited()


def test_full_reference_title_from_visible_tooltip():
    page = MagicMock(url=config.FBE_REFERENCE_URL)
    page.get_by_text.return_value = locator()
    page.get_by_role.return_value = locator()
    page.locator.return_value = title_locator = locator(1)
    video = asyncio.run(video_inspection.read_video(page))
    assert video == video_inspection.Video("video_ready", config.FBE_REFERENCE_VIDEO_TITLE)
    title_locator.get_attribute.assert_awaited_once_with("title")


def test_reference_recognizes_title_in_verified_custom_artifact(tmp_path, monkeypatch):
    title = "01 – FBE – How Sales Funnels Book Local Service Clients"
    monkeypatch.setattr(config, "ROOT", tmp_path)
    page = MagicMock(url=config.FBE_REFERENCE_URL)
    page.get_by_text.return_value = page.get_by_role.return_value = locator()
    row = locator(1)
    row.get_by_text.return_value = text = locator(1)
    text.all_text_contents.return_value = [title]
    page.locator.side_effect = lambda selector: row if selector == "artifact-library-item" else locator()
    result = asyncio.run(video_inspection.read_video(page))
    assert result == video_inspection.Video("video_ready", title)
    assert fbe_video_path("01", result.title).name == "01-FBE-How Sales Funnels Book Local Service Clients.mp4"


def test_locator_report_is_written_when_studio_has_no_recognized_title(tmp_path, capsys):
    page = MagicMock(url=config.FBE_REFERENCE_URL)
    page.is_closed.return_value = False
    page.evaluate = AsyncMock(return_value={"visibleStudioText": 1, "titleMatches": 0})
    control = locator()
    control.or_.return_value = control
    control.and_.return_value = control
    page.get_by_role.return_value = page.get_by_text.return_value = page.locator.return_value = control
    destination = tmp_path / "logs" / "video-locators.json"
    assert asyncio.run(save_locator_report(page, config.BrowserConfig(sign_in_seconds=1), destination)) == "locator_report_saved"
    report = json.loads(destination.read_text(encoding="utf-8"))
    assert report["reference_page"] and report["titleMatches"] == 0
    assert "sign in" not in capsys.readouterr().out.lower()
    control.click.assert_not_called()


def test_reference_notebook_waits_for_studio_controls(monkeypatch):
    page = MagicMock(url=config.FBE_REFERENCE_URL)
    page.is_closed.return_value = False
    studio = locator(1)
    marker = locator()
    marker.count.side_effect = [0, 1]
    page.get_by_text.side_effect = lambda text, **_: (
        studio if text == "Studio" else marker if text is video_inspection.VIDEO_LABEL else locator()
    )
    page.get_by_role.return_value = page.locator.return_value = locator()
    read = AsyncMock(return_value=video_inspection.Video("VIDEO_QUOTA_REACHED"))
    monkeypatch.setattr(video_inspection, "read_video", read)

    async def run():
        assert await video_inspection.observe_reference_video(
            page, config.BrowserConfig(sign_in_seconds=2), download_approved=False,
        ) == "VIDEO_QUOTA_REACHED"

    asyncio.run(run())
    assert marker.count.await_count == 2
    read.assert_awaited_once_with(page)


def test_diagnostic_waits_past_initial_studio_heading(tmp_path, monkeypatch):
    import locator_diagnostics

    page = MagicMock(url=config.FBE_REFERENCE_URL)
    page.is_closed.return_value = False
    page.evaluate = AsyncMock(side_effect=[
        {"visibleStudioText": 1, "titleMatches": 0},
        {"visibleStudioText": 1, "titleMatches": 1},
    ])
    control = locator()
    control.or_.return_value = control
    control.and_.return_value = control
    page.get_by_role.return_value = page.get_by_text.return_value = page.locator.return_value = control
    monkeypatch.setattr(locator_diagnostics, "reference_notebook_state",
                        AsyncMock(side_effect=["notebook_loading", "notebook_ready"]))
    destination = tmp_path / "video-locators.json"
    asyncio.run(save_locator_report(page, config.BrowserConfig(sign_in_seconds=2), destination))
    report = json.loads(destination.read_text(encoding="utf-8"))
    assert report["states"] == ["notebook_loading", "notebook_ready"]
    assert report["titleMatches"] == 1


def test_verified_title_uses_one_prefix(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path.resolve())
    expected = tmp_path / "output" / "FBE" / "01-FBE-How Sales Funnels Book Local Service Clients.mp4"
    assert fbe_video_path("01", config.FBE_REFERENCE_VIDEO_TITLE) == expected
    assert fbe_video_path("1", "How Sales Funnels Book Local Service Clients") == expected


@pytest.mark.parametrize("content, outcome", [(MP4, "video_downloaded"), (b"<html>", "video_download_invalid")])
@pytest.mark.parametrize("use_menu", [False, True])
def test_download_and_skip_duplicate(tmp_path, monkeypatch, content, outcome, use_menu):
    monkeypatch.setattr(config, "ROOT", tmp_path.resolve())
    actions = locator(1)
    card = locator(1)
    page = MagicMock(url=config.FBE_REFERENCE_URL)
    menu_button = locator(1)
    if use_menu:
        direct = locator()
        direct.or_.return_value = direct
        card.get_by_role.side_effect = lambda role, name: (
            menu_button if name == video_inspection.MENU_LABEL else direct
        )
        visible_menus = locator()
        visible_menus.get_by_role.return_value = actions
        page.get_by_role.return_value = visible_menus
        actions.first.wait_for = AsyncMock()
    else:
        card.get_by_role.return_value.or_.return_value = actions
    download = MagicMock()
    download.failure = AsyncMock(return_value=None)
    stages = []

    async def save_as(path):
        assert any(step["stage"] == "DOWNLOAD_COMPLETED" for step in stages)
        path.write_bytes(content)

    download.save_as = AsyncMock(side_effect=save_as)

    async def run():
        page.expect_download.return_value.__aenter__.return_value.value = asyncio.Future()
        page.expect_download.return_value.__aenter__.return_value.value.set_result(download)
        return await download_video(
            page, card, "01", config.FBE_REFERENCE_VIDEO_TITLE, 1_000,
            page_is_expected=video_inspection.is_reference_page,
            download_label=video_inspection.DOWNLOAD_LABEL, menu_label=video_inspection.MENU_LABEL,
            stages=stages,
        )

    target = tmp_path / "output" / "FBE" / "01-FBE-How Sales Funnels Book Local Service Clients.mp4"
    assert asyncio.run(run()) == outcome
    names = [step["stage"] for step in stages]
    assert names[:6] == [
        "DOWNLOAD_CONTROL_CHECKED", "DOWNLOAD_LISTENER_REGISTERED", "DOWNLOAD_ACTION_CLICKED",
        "DOWNLOAD_EVENT_RECEIVED", "DOWNLOAD_COMPLETED", "TEMPORARY_FILE_SAVED",
    ]
    download.failure.assert_awaited_once()
    if outcome == "video_downloaded":
        assert names[6:] == ["MP4_VALIDATED", "FILE_SAVED"]
        assert target.read_bytes() == MP4
        assert asyncio.run(run()) == "video_already_present"
    else:
        assert names[6:] == ["MP4_INVALID"]
        assert not target.exists()
        target.write_bytes(b"existing invalid file")
        assert asyncio.run(run()) == "video_filename_conflict"
        assert target.read_bytes() == b"existing invalid file"
    actions.click.assert_awaited_once()
    assert menu_button.click.await_count == int(use_menu)
    assert list(target.parent.iterdir()) == [target]


@pytest.mark.parametrize("count, enabled", [(1, False), (2, True)])
def test_unavailable_download_does_not_start_transfer(tmp_path, monkeypatch, count, enabled):
    monkeypatch.setattr(config, "ROOT", tmp_path.resolve())
    actions = locator(count)
    actions.is_enabled.return_value = enabled
    player = locator(1)
    player.get_by_role.return_value.or_.return_value = actions
    page = MagicMock(url=config.FBE_REFERENCE_URL)
    outcome = asyncio.run(download_video(
        page, player, "01", config.FBE_REFERENCE_VIDEO_TITLE, 1_000,
        page_is_expected=video_inspection.is_reference_page,
        download_label=video_inspection.DOWNLOAD_LABEL, menu_label=video_inspection.MENU_LABEL,
    ))
    assert outcome == "video_download_control_unverified"
    actions.click.assert_not_awaited()
    page.expect_download.assert_not_called()
    assert not list((tmp_path / "output" / "FBE").iterdir())


def test_incomplete_mp4(tmp_path):
    path = tmp_path / "partial.mp4"
    path.write_bytes(MP4[:-1])
    assert not is_mp4(path)


@pytest.mark.parametrize("labels,disabled,block,expected,fallback", [
    (["Share", "Rename", "Download", "View prompt and sources", "Open in new tab", "Delete"], False, False, None, False),
    (["Download", "Rename", "Delete"], False, False, None, False),
    (["Delete", "Unexpected", "Share", "  dOwNlOaD  "], False, False, None, False),
    (["Share", "Download video", "Rename"], False, False, None, False),
    (["Delete", "Download   MP4", "Share"], False, False, None, False),
    (["Downloadable", "Delete download", "Remove downloaded file", "Download settings"], False, False,
     "DOWNLOAD_ACTION_NOT_FOUND", True),
    (["Share", "Download"], True, False, "DOWNLOAD_ACTION_DISABLED", False),
    (["Download", "Download MP4"], False, False, "DOWNLOAD_ACTION_AMBIGUOUS", False),
    (["Download"], False, True, "ARTIFACT_MENU_ASSOCIATION_UNVERIFIED", False),
])
def test_artifact_menu_semantics(labels, disabled, block, expected, fallback):
    page, row, options, items, menus, actions = mock_artifact_menu(labels, disabled, block)
    stages = []
    selected, retry = asyncio.run(artifact_menu_action(page, row, 1_000, lambda _: True, stages))
    assert retry is fallback
    if expected is None:
        assert selected is actions
        assert stages[-1]["stage"] == "DOWNLOAD_ACTION_MATCHED"
    else:
        assert selected is None
        assert stages[-1]["stage"] == expected
    options.click.assert_awaited() if not block else options.click.assert_not_awaited()
    actions.click.assert_not_awaited()
    page.keyboard.press.assert_awaited_once_with("Escape") if fallback else page.keyboard.press.assert_not_awaited()


def mock_artifact_menu(labels, disabled=False, block=False):
    page = MagicMock(url=config.FBE_REFERENCE_URL)
    page.keyboard.press = AsyncMock()
    row, options, items, menus = locator(1), locator(1), locator(), locator()
    options.get_attribute.return_value = None
    options.or_.return_value = options
    row.get_by_role.return_value = options
    items.count.return_value = int(block)
    items.all_text_contents.return_value = labels
    items.evaluate_all = AsyncMock(return_value=[" ".join(label.split()).lower() for label in labels])
    items.first.wait_for = AsyncMock()
    actions = locator(sum(bool(ACTION_LABEL.fullmatch(label)) for label in labels))
    actions.is_enabled.return_value = not disabled
    page.get_by_role.side_effect = lambda role, name=None: (
        menus if role == "menu" else actions if name is ACTION_LABEL else items
    )
    return page, row, options, items, menus, actions


@pytest.mark.parametrize("labels,player_used", [(["Rename", "Download", "Delete"], False), (["Share", "Delete"], True)])
def test_artifact_download_reuses_transfer_and_safe_fallback(tmp_path, monkeypatch, labels, player_used):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    page, row, options, _, _, actions = mock_artifact_menu(labels)
    player, player_action = locator(1), locator(1)
    player.get_by_role.return_value.or_.return_value = player_action
    fallback = AsyncMock(return_value=player)
    download = MagicMock()
    download.failure = AsyncMock(return_value=None)
    download.save_as = AsyncMock(side_effect=lambda path: path.write_bytes(MP4))
    stages = []

    async def click(**_):
        assert stages[-1]["stage"] == "DOWNLOAD_LISTENER_REGISTERED"

    (player_action if player_used else actions).click.side_effect = click

    async def run():
        pending = page.expect_download.return_value.__aenter__.return_value
        pending.value = asyncio.Future()
        pending.value.set_result(download)
        return await download_video(
            page, None, "01", config.FBE_REFERENCE_VIDEO_TITLE, 1_000,
            page_is_expected=video_inspection.is_reference_page, download_label=ACTION_LABEL,
            menu_label=video_inspection.MENU_LABEL, artifact=row, player_fallback=fallback, stages=stages,
        )

    assert asyncio.run(run()) == "video_downloaded"
    assert fallback.await_count == int(player_used)
    assert options.click.await_count == 1
    assert asyncio.run(run()) == "video_already_present"
    assert options.click.await_count == 1


def test_artifact_menu_rejects_unrelated_controlled_popup():
    page, row, options, _, _, actions = mock_artifact_menu(["Download"])
    options.get_attribute.return_value = "unrelated-menu"
    page.locator.return_value = locator()
    stages = []
    assert asyncio.run(artifact_menu_action(page, row, 1_000, lambda _: True, stages)) == (None, False)
    assert stages[-1]["reason"] == "aria_controls_mismatch"
    actions.click.assert_not_awaited()


def test_download_event_timeout_records_stage_without_output(tmp_path, monkeypatch):
    from playwright.async_api import TimeoutError

    monkeypatch.setattr(config, "ROOT", tmp_path)
    actions = locator(1)
    player = locator(1)
    player.get_by_role.return_value.or_.return_value = actions
    page = MagicMock(url=config.FBE_REFERENCE_URL)
    page.is_closed.return_value = False
    page.expect_download.return_value.__aexit__.side_effect = TimeoutError("private browser text")
    stages = []
    outcome = asyncio.run(download_video(
        page, player, "01", config.FBE_REFERENCE_VIDEO_TITLE, 1_000,
        page_is_expected=video_inspection.is_reference_page,
        download_label=video_inspection.DOWNLOAD_LABEL, menu_label=video_inspection.MENU_LABEL,
        stages=stages,
    ))
    assert outcome == "video_download_failed"
    assert stages[-1] == {"stage": "DOWNLOAD_STAGE_FAILED", "operation": "download_event",
                          "error": "TimeoutError", "errno": None}
    assert not list((tmp_path / "output" / "FBE").iterdir())


def test_download_cli_writes_stage_report_on_failure(tmp_path, monkeypatch):
    import sys
    import main

    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(main, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["main.py", "--existing-video", "--download-approved"])

    async def probe(config, *, stages, **_):
        stages.append({"stage": "PLAYER_STAGE_FAILED", "operation": "player_lookup", "error": "TimeoutError"})
        return "video_player_unverified"

    monkeypatch.setattr(main, "probe", probe)
    assert main.main() == 1
    report = json.loads((tmp_path / "logs" / "video-download.json").read_text(encoding="utf-8"))
    assert report["started_at"] <= report["finished_at"]
    assert report["outcome"] == "video_player_unverified"
    assert report["stages"][-1]["stage"] == "PLAYER_STAGE_FAILED"
