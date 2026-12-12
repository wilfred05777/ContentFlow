import argparse
import asyncio
import logging
import sqlite3
from datetime import UTC, datetime

from playwright.async_api import Error

from browser_worker import probe
from config import FBE_REFERENCE_SEQUENCE, FBE_REFERENCE_URL, LIVE_DB, LOG_DIR, ROOT, BrowserConfig
from download_manager import existing_result, record_stage
from job_store import JobStore
from locator_diagnostics import write_locator_report
from log_setup import configure_logging
from output_paths import initialize_directories


def reference_target(title):
    return JobStore(LIVE_DB).reference_target(FBE_REFERENCE_SEQUENCE, FBE_REFERENCE_URL, title)


def record_download(title, path):
    if existing_result(path) != "video_already_present":
        raise ValueError("The reference output could not be revalidated for the dashboard.")
    try:
        job_id = JobStore(LIVE_DB).record_reference_download(
            sequence=FBE_REFERENCE_SEQUENCE, notebook_url=FBE_REFERENCE_URL, title=title, path=path,
        )
    except (ValueError, OSError, sqlite3.Error) as error:
        logging.getLogger("contentflow").error("Dashboard registration failed for %s (%s).", path, error)
        raise ValueError("The validated file was retained. Resolve the dashboard error and rerun to register it.") from error
    logging.getLogger("contentflow").info("Dashboard job=%d path=%s size=%d bytes", job_id, path, path.stat().st_size)


def main() -> int:
    parser = argparse.ArgumentParser(description="Observe the NotebookLM interface in dedicated Chrome.")
    parser.add_argument("--sign-in-seconds", type=float, default=180)
    parser.add_argument("--existing-video", action="store_true", help="Inspect the existing FBE 01 notebook.")
    parser.add_argument("--download-approved", action="store_true", help="Download one video after owner approval.")
    parser.add_argument("--diagnose-video", action="store_true", help="Save a sanitized locator report (on failure in download mode).")
    args = parser.parse_args()
    if args.download_approved and not args.existing_video:
        parser.error("--download-approved requires --existing-video")
    if args.diagnose_video and not args.existing_video:
        parser.error("--diagnose-video requires --existing-video")
    configure_logging()
    logger = logging.getLogger("contentflow")
    stages = [] if args.download_approved else None
    started_at = datetime.now(UTC)
    outcome = "interrupted"
    try:
        initialize_directories()
        config = BrowserConfig(sign_in_seconds=args.sign_in_seconds)
        if args.existing_video:
            report = ROOT / LOG_DIR / "video-locators.json" if args.diagnose_video else None
            outcome = asyncio.run(probe(config, existing_video=True, download_approved=args.download_approved,
                                        diagnostic=report,
                                        target_for_title=reference_target if args.download_approved else None,
                                        on_download=record_download if args.download_approved else None,
                                        stages=stages))
        else:
            outcome = asyncio.run(probe(config))
    except ValueError as error:
        outcome = "probe_error"
        if stages is not None:
            record_stage(stages, "PROBE_STOPPED", error=type(error).__name__)
        logger.error("%s", error)
        return 2
    except (Error, OSError, sqlite3.Error) as error:
        outcome = "probe_error"
        if stages is not None:
            record_stage(stages, "PROBE_STOPPED", error=type(error).__name__, errno=getattr(error, "errno", None))
        logger.error("ContentFlow stopped (%s).", error if isinstance(error, (OSError, sqlite3.Error))
                     else type(error).__name__)
        return 2
    except KeyboardInterrupt:
        return 130
    finally:
        if stages is not None:
            try:
                write_locator_report(ROOT / LOG_DIR / "video-download.json", {
                    "started_at": started_at.isoformat(), "finished_at": datetime.now(UTC).isoformat(),
                    "outcome": outcome, "stages": stages,
                })
            except OSError as error:
                logger.warning("Could not write the download stage report (%s).", type(error).__name__)
    logger.info("Probe outcome=%s", outcome)
    return 0 if outcome in {"ready", "video_ready", "video_downloaded", "video_already_present", "locator_report_saved"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
