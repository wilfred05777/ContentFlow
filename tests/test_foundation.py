import asyncio
import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

import browser_worker
import config
from output_paths import fbe_video_path
from records import TestRecord as FixtureRecord, format_sequence, sanitize_filename


@pytest.fixture
def record():
    return FixtureRecord("FBE", "02", "", "https://example.test/article", '  say "hello"\n  ')


def test_reference_fixture_and_prompt_preservation(record):
    fixture = Path(__file__).parent / "fixtures" / "fbe-02.json"
    reference = FixtureRecord(**json.loads(fixture.read_text(encoding="utf-8")))
    assert reference.sequence == "02"
    assert reference.blog_url == "https://www.funnelbuilders.expert/blog/What-are-sales-funnels"
    assert reference.prompt == (
        'use hook, story offer and create a short video "What are sales funnels" focused '
        'on "Services Based Businesses" and add a call to action at the end to contact funnelbuilders.expert.'
    )
    assert record.prompt == '  say "hello"\n  '


@pytest.mark.parametrize("value, expected", [("2", "02"), ("02", "02"), ("201", "201"), ("002", "002")])
def test_sequence(value, expected):
    assert format_sequence(value) == expected


@pytest.mark.parametrize("value", ["", "-1", "2.5", "A2", "٢"])
def test_invalid_sequence(value):
    with pytest.raises(ValueError, match="Sequence"):
        format_sequence(value)


@pytest.mark.parametrize(
    "name, expected",
    [
        ('02-FBE-a:b<c>?".mp4', "02-FBE-a_b_c___.mp4"),
        ("a/b\\c|d*", "a_b_c_d_"),
        ("report. ", "report"),
        ("NUL.mp4", "_NUL.mp4"),
        ("LPT¹.txt", "_LPT¹.txt"),
        ("..", "_"),
    ],
)
def test_windows_filename(name, expected):
    assert sanitize_filename(name) == expected


@pytest.mark.parametrize("value", ["", " ", "example.test", "file:///tmp/a", "https://", None])
def test_missing_or_invalid_url(record, value):
    with pytest.raises(ValueError, match="Blog URL"):
        replace(record, blog_url=value)


@pytest.mark.parametrize("value", ["", " \n ", None])
def test_missing_prompt(record, value):
    with pytest.raises(ValueError, match="Prompt"):
        replace(record, prompt=value)


@pytest.mark.parametrize("options", [{"navigation_ms": 0}, {"navigation_ms": 1.5}, {"sign_in_seconds": float("nan")}, {"sign_in_seconds": 901}])
def test_invalid_config(options):
    with pytest.raises(ValueError):
        config.BrowserConfig(**options)


def test_fbe_output_path_creates_directory_on_demand(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path.resolve())
    assert not (tmp_path / "output").exists()
    with pytest.raises(ValueError, match="Video title"):
        fbe_video_path("02", " ")
    assert not (tmp_path / "output").exists()

    expected = tmp_path / "output" / "FBE" / "02-FBE-What_ are sales funnels.mp4"
    assert fbe_video_path("2", "What: are sales funnels ") == expected
    assert fbe_video_path("02", "What: are sales funnels") == expected
    assert expected.parent.is_dir()
    assert not expected.exists()


def test_contentflow_git_exclusions(tmp_path):
    root = tmp_path.resolve()
    (root / ".gitignore").write_bytes((Path(__file__).resolve().parents[1] / ".gitignore").read_bytes())
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    ignored = (
        b"browser_profiles/contentflow/Default/Network/Cookies\0.venv/Scripts/python.exe\0"
        b"logs/probe.log\0output/FBE/video.mp4\0video.mp4\0video.mp4.crdownload\0"
        b"video.tmp\0video.temp\0video.part\0.pytest_cache/run/file\0"
        b"InventoryCore-Phase-4A/docs/AUTHENTICATION.md\0"
    )
    result = subprocess.run(
        ["git", "check-ignore", "-z", "--stdin"], cwd=root, capture_output=True, check=True,
        input=ignored + b"main.py\0output_paths.py\0",
    )
    assert result.stdout == ignored


def test_profile_path_and_git_exclusion(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    monkeypatch.setattr(config, "ROOT", root)
    profile = config.BrowserConfig().profile_path()
    assert profile == root / "browser_profiles" / "contentflow"
    (root / ".gitignore").write_bytes((Path(__file__).resolve().parents[1] / ".gitignore").read_bytes())
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    result = subprocess.run(
        ["git", "check-ignore", "-z", "--stdin"], cwd=root, capture_output=True, check=True,
        input=b"browser_profiles/contentflow/Default/Network/Cookies\0browser_profiles/contentflow/Local State\0main.py\0",
    )
    assert result.stdout == (
        b"browser_profiles/contentflow/Default/Network/Cookies\0browser_profiles/contentflow/Local State\0"
    )
    profile.parent.mkdir()
    profile.write_text("not a directory")
    with pytest.raises(ValueError, match="directory"):
        config.BrowserConfig().profile_path()


def test_manual_sign_in_transition(monkeypatch, caplog):
    monkeypatch.setattr(browser_worker, "interface_state", AsyncMock(side_effect=["sign_in", "ready"]))
    page = type("OpenPage", (), {"is_closed": lambda self: False})()
    with caplog.at_level("INFO"):
        assert asyncio.run(browser_worker.observe_interface(page, config.BrowserConfig())) == "ready"
    assert "Continue manually" in caplog.text


@pytest.mark.parametrize("closed, expected", [(False, "navigation_error"), (True, "closed")])
def test_secure_probe_handles_navigation_failure(monkeypatch, tmp_path, closed, expected):
    monkeypatch.setattr(config, "ROOT", tmp_path.resolve())
    page = MagicMock()
    page.goto = AsyncMock(side_effect=browser_worker.Error("Page.goto: net::ERR_NETWORK_ACCESS_DENIED"))
    page.is_closed.return_value = closed
    context = MagicMock(pages=[page], close=AsyncMock())
    launch = AsyncMock(return_value=context)
    driver = MagicMock()
    driver.__aenter__.return_value.chromium.launch_persistent_context = launch
    monkeypatch.setattr(browser_worker, "async_playwright", lambda: driver)

    assert asyncio.run(browser_worker.probe(config.BrowserConfig())) == expected
    launch.assert_awaited_once_with(
        tmp_path.resolve() / "browser_profiles" / "contentflow",
        channel="chrome", headless=False, accept_downloads=False, chromium_sandbox=True,
        timeout=30_000,
    )
    context.close.assert_awaited_once()


def test_console_log_streams():
    result = subprocess.run(
        [sys.executable, "-c", "import logging; from log_setup import configure_logging; "
         "configure_logging(); logging.info('status'); logging.error('failure')"],
        capture_output=True, text=True, check=True,
    )
    assert result.stdout.strip() == "INFO root status"
    assert result.stderr.strip() == "ERROR root failure"


@pytest.mark.parametrize(
    "text, controls, expected",
    [
        ([], [("link", "Sign in")], "sign_in"),
        ([], [("heading", "My notebooks")], "authenticated_homepage"),
        (["You have reached the maximum number of notebooks."], [], "NOTEBOOK_LIMIT_REACHED"),
        (["You have reached the maximum number of notebooks."],
         [("button", "Create notebook")], "NOTEBOOK_LIMIT_REACHED"),
        (["You have reached your daily limit for video overviews."], [], "VIDEO_QUOTA_REACHED"),
        ([], [("button", "Create notebook")], "ready"),
        ([], [("button", "Create notebook")] * 2, "ambiguous"),
        ([], [], "unknown"),
    ],
)
def test_semantic_locator_states(text, controls, expected):
    def locator(matches):
        result = MagicMock(count=AsyncMock(return_value=len(matches)), all=AsyncMock(return_value=matches))
        result.filter.return_value = result
        return result

    page = MagicMock(url="https://notebook.google.com/")
    page.get_by_text.side_effect = lambda pattern: locator([value for value in text if pattern.search(value)])
    page.get_by_role.side_effect = lambda role, name: locator([
        value for kind, value in controls if kind == role and name.search(value)
    ])
    assert asyncio.run(browser_worker.interface_state(page)) == expected
