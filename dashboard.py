import argparse
import asyncio
import logging
import os
import re
import sqlite3
import threading
import time
import webbrowser
from contextlib import asynccontextmanager, contextmanager, suppress
from pathlib import Path
from typing import Literal
from uuid import uuid4

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from companion import EXTENSION_ORIGIN, REPORT, READ_ONLY, install_companion, workspace
from batch_manager import BatchManager
from config import DEMO_DB, LIVE_DB, OUTPUT_DIR, ROOT
from demo_workflow import demo_session
from download_manager import is_mp4
from google_oauth import GoogleConnection
from job_store import JobStore, integrity_detail
from notebook_workflow import live_session
from notebook_connections import AccountSwitch, NotebookConnections, ProfileInput
from output_paths import checked_output_file, initialize_directories, output_setting, project_output, resolve_output
from spreadsheet_reader import DEFAULT_COLUMNS, column_index, parse_csv, parse_rows, read_google_rows

WEB = ROOT / "dashboard_web"
LOGGER = logging.getLogger("contentflow.dashboard")


class ProjectInput(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    prefix: str = Field(pattern=r"^[A-Z0-9]{1,12}$")
    spreadsheet: str = ""
    worksheet: str = ""
    columns: dict[str, str] = Field(default_factory=lambda: DEFAULT_COLUMNS.copy())
    output_dir: str = ""
    default_workflow: str = Field(default="", max_length=32)
    default_batch_size: Literal[1, 3, 5, 10] | None = None


class SettingsInput(BaseModel):
    batch_size: Literal[1, 3, 5, 10] = 10
    concurrency: int = Field(default=10, ge=1, le=10)
    pacing_seconds: float = Field(default=2, ge=0, le=120)
    sign_in_seconds: int = Field(default=180, ge=1, le=900)
    navigation_ms: int = Field(default=30000, ge=1000, le=120000)
    generation_seconds: int = Field(default=1800, ge=1, le=14400)
    output_dir: str = OUTPUT_DIR.as_posix()
    log_level: Literal["INFO", "WARNING", "ERROR"] = "INFO"
    browser_channel: Literal["chrome"] = "chrome"
    video_format: Literal["Short"] = "Short"


class SourceInput(BaseModel):
    csv_text: str | None = Field(default=None, max_length=2_000_000)
    header: bool = True
    first_sequence: int | None = Field(default=None, ge=0, le=999999999)
    last_sequence: int | None = Field(default=None, ge=0, le=999999999)
    selected: list[str] | None = Field(default=None, max_length=10000)


class ImportInput(BaseModel):
    preview_id: str
    selected: list[str] = Field(min_length=1, max_length=10000)


class BatchInput(BaseModel):
    project_id: int
    ids: list[int] = Field(min_length=1, max_length=10)
    live_approval: bool = False
    notebook_profile: str | None = None
    selection_revision: str | None = None


def validated_download(job, *, live):
    if job["status"] != "completed" or job["download_status"] != "validated" or not job["output_path"]:
        return None
    try:
        path = checked_output_file(Path(job["output_path"]), live=live)
        if path.is_file() and path.stat().st_size == job["file_size"] and is_mp4(path):
            return path
    except (OSError, ValueError):
        return None


@contextmanager
def instance_lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as file:
        if file.tell() == 0:
            file.write(b"0")
            file.flush()
        file.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError("ContentFlow is already running for this database.") from None
        yield


def create_app(db_path: Path, *, live=False, session=None):
    @asynccontextmanager
    async def lifespan(application):
        initialize_directories()
        with instance_lock(db_path.with_suffix(".lock")):
            store = JobStore(db_path)
            store.recover()
            manager = BatchManager(store, session or (live_session if live else demo_session), live=live)
            application.state.store = store
            application.state.manager = manager
            notebook = NotebookConnections(store, manager)
            application.state.notebook = notebook

            # Sheets consent can remain pending after a provider-side 403.
            # Local execution depends only on the dedicated Notebook session.
            manager.before_start = notebook.ensure_closed
            manager.workspace = workspace.get
            manager.require_workspace = application.state.require_workspace
            try:
                yield
            finally:
                await notebook.stop()
                if manager.task and not manager.task.done():
                    manager.task.cancel()
                    with suppress(asyncio.CancelledError):
                        await manager.task

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.workspace_binding = install_companion(app, live)
    previews = {}
    app.state.google = GoogleConnection(db_path.with_name("google-oauth.dpapi"), live)

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        host = request.headers.get("host", "")
        if not re.fullmatch(r"(?:localhost|127\.0\.0\.1)(?::[0-9]{1,5})?", host):
            return JSONResponse({"detail": "Local host required."}, status_code=403)
        origin = request.headers.get("origin")
        if request.url.path == REPORT:
            if (origin != EXTENSION_ORIGIN or request.method != "POST" or host != "127.0.0.1:8765"
                    or request.headers.get("x-contentflow") != "companion"):
                return JSONResponse({"detail": "Paired extension required."}, status_code=403)
            return await call_next(request)
        if origin and origin != f"http://{host}":
            return JSONResponse({"detail": "Cross-origin access rejected."}, status_code=403)
        if request.method not in {"GET", "HEAD", "OPTIONS"} and request.headers.get("x-contentflow") != "dashboard":
            return JSONResponse({"detail": "Dashboard request header required."}, status_code=403)
        key = request.headers.get("x-workspace") if live else None
        if key and request.method == "POST":
            if request.url.path.startswith("/api/notebook/"):
                return JSONResponse({"detail": "Select Advanced Tools to manage dedicated profiles."}, status_code=403)
            if request.url.path.startswith("/api/batches") and not app.state.workspace_binding(key)["verified"]:
                return JSONResponse({"detail": READ_ONLY}, status_code=403)
        token = workspace.set(key)
        try:
            response = await call_next(request)
        finally:
            workspace.reset(token)
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        return response

    @app.exception_handler(ValueError)
    async def invalid(request, error):
        return JSONResponse({"detail": str(error)}, status_code=400)

    @app.exception_handler(sqlite3.IntegrityError)
    async def conflict(request, error):
        detail = integrity_detail(error) or "The operation failed a database integrity check."
        route = request.scope.get("route")
        LOGGER.warning("Database rejected operation=%s code=%s detail=%s",
                       getattr(route, "name", "unknown"), error.sqlite_errorname, detail)
        return JSONResponse({"detail": detail}, status_code=409)

    @app.get("/")
    def home():
        return FileResponse(WEB / "index.html")

    @app.get("/api/state")
    def state(project_id: int = 1):
        store = app.state.store
        batch = next(iter(store.rows("SELECT * FROM batches ORDER BY id DESC LIMIT 1")), None)
        jobs = store.jobs(project_id)
        events = store.rows(
            """SELECT events.*, jobs.project_id, jobs.record_id,
               (SELECT prior.status FROM events prior WHERE prior.job_id=events.job_id AND prior.id<events.id
                AND prior.status NOT IN ('generation_confirmed','sha256') ORDER BY prior.id DESC LIMIT 1) previous_status,
               jobs.attempts FROM events LEFT JOIN jobs ON jobs.id=events.job_id
               WHERE (jobs.project_id=? OR events.job_id IS NULL) AND events.status NOT IN ('notebook_profile','execution_approval','availability','sha256')
               ORDER BY events.id DESC LIMIT 120""", (project_id,),
        )
        settings = store.settings()
        settings.pop("notebook_bindings", None)
        metrics = {key: store.rows(query, args)[0]["n"] for key, query, args in (
            ("projects", "SELECT COUNT(*) n FROM projects", ()),
            ("sources", "SELECT COUNT(*) n FROM data_sources WHERE project_id=?", (project_id,)),
            ("workflows", "SELECT COUNT(DISTINCT workflow) n FROM workflow_versions WHERE project_id=?", (project_id,)),
        )}
        provenance = store.rows("""SELECT w.job_id,w.action,w.record,e.id plan_id,
                           json_extract(e.snapshot,'$.source') source,json_extract(e.snapshot,'$.worksheet') worksheet,
                           json_extract(e.snapshot,'$.config.name') workflow,json_extract(e.snapshot,'$.version') version,
                           json_extract(e.snapshot,'$.config.batch_size') batch_size,
                           json_extract(e.snapshot,'$.notebook_profile') profile, json_extract(e.snapshot,'$.verified_account') email
                           FROM workflow_jobs w JOIN execution_plans e ON e.id=w.plan_id WHERE e.project_id=?""", (project_id,))
        by_job = {entry["job_id"]: entry for entry in provenance}
        for job in jobs:
            if job["id"] in by_job:
                job["provenance"] = by_job[job["id"]]
        profiles = {row["batch_id"]: row["detail"] for row in store.rows(
            "SELECT batch_id,detail FROM events WHERE status='notebook_profile'")}
        downloads = []
        unavailable = []
        for job in jobs:
            profile = profiles.get(job["batch_id"], "contentflow")
            if ((job.get("provenance") or {}).get("profile") or "").startswith("workspace-"):
                job["account"] = job["provenance"]["email"]
            else:
                job["account"] = settings.get("notebook_profiles", {}).get(profile, "Original Notebook profile")
            path = validated_download(job, live=live)
            if path is not None:
                downloads.append({**job, "filename": path.name})
            elif job["status"] == "completed" and job["download_status"] == "validated":
                job["missing_output"] = bool(job["output_path"] and job["notebook_url"] and job["video_title"]
                    and not Path(job["output_path"]).exists() and not Path(job["output_path"]).is_symlink()
                    and (not live or job.get("provenance") or job["batch_id"]))
                unavailable.append({**job, "filename": Path(job["output_path"] or "").name})
        project_batch = store.rows("""SELECT b.* FROM batches b WHERE EXISTS
            (SELECT 1 FROM jobs j WHERE j.batch_id=b.id AND j.project_id=?) ORDER BY b.id DESC LIMIT 1""",
                                   (project_id,))
        return dict(metrics=metrics, unavailable_downloads=unavailable, live=live, projects=store.projects(), settings=settings, jobs=jobs, downloads=downloads,
                    events=events,
                    project_batch=next(iter(project_batch), None),
                    batch=batch)

    @app.post("/api/projects/{project_id}/select")
    async def select_project(project_id: int):
        app.state.store.project(project_id)
        if live and workspace.get():
            app.state.change_workspace_project(workspace.get())
        elif live:
            app.state.store.save_settings({"selection_revision": uuid4().hex})
        return {"id": project_id}

    @app.post("/api/projects")
    @app.put("/api/projects/{project_id}")
    def save_project(data: ProjectInput, project_id: int | None = None):
        if not data.name.strip():
            raise ValueError("Project name is required.")
        if set(data.columns) != set(DEFAULT_COLUMNS) or len({column_index(x) for x in data.columns.values()}) != 4:
            raise ValueError("Provide four distinct column letters.")
        values = data.model_dump()
        if data.spreadsheet:
            from sheets_source import spreadsheet_identity
            spreadsheet_identity(data.spreadsheet)
        if not values["output_dir"] and project_id is None:
            values["output_dir"] = (OUTPUT_DIR / data.prefix).as_posix()
        if values["output_dir"]:
            resolve_output(values["output_dir"], live=live)
            values["output_dir"] = output_setting(values["output_dir"]).as_posix()
        return {"id": app.state.store.save_project(project_id, values)}

    @app.put("/api/settings")
    def save_settings(data: SettingsInput):
        values = data.model_dump()
        directory = data.output_dir or OUTPUT_DIR
        resolve_output(directory, live=live)
        values["output_dir"] = output_setting(directory).as_posix()
        app.state.store.save_settings(values)
        return values

    def get_records(project_id, data):
        project = app.state.store.project(project_id)
        if data.csv_text is None:
            if not live:
                raise ValueError("Google Sheets access is available only in live mode.")
            token = (app.state.google.access_token() if app.state.google.status().get("read")
                     else os.environ.get("CONTENTFLOW_SHEETS_ACCESS_TOKEN", ""))
            rows = read_google_rows(project["spreadsheet"], project["worksheet"], token)
            result = parse_rows(rows, project["prefix"], project["columns"], data.header)
        else:
            result = parse_csv(data.csv_text, project["prefix"], project["columns"], data.header)
        lower, upper = data.first_sequence or 0, data.last_sequence if data.last_sequence is not None else 999999999
        if lower > upper:
            raise ValueError("Sequence range starts after its end.")
        selected = {int(value) for value in data.selected} if data.selected is not None else None
        result["records"] = [
            row for row in result["records"] if lower <= int(row["sequence"]) <= upper
            and (selected is None or int(row["sequence"]) in selected)
        ]
        return result

    @app.post("/api/projects/{project_id}/preview")
    async def preview(project_id: int, data: SourceInput):
        result = await asyncio.to_thread(get_records, project_id, data)
        now = time.monotonic()
        while previews and (len(previews) >= 8 or next(iter(previews.values()))[0] < now):
            del previews[next(iter(previews))]
        preview_id = uuid4().hex
        previews[preview_id] = (now + 900, project_id, result)
        return {"preview_id": preview_id, **result}

    @app.post("/api/projects/{project_id}/import")
    async def import_records(project_id: int, data: ImportInput):
        snapshot = previews.get(data.preview_id)
        if not snapshot or snapshot[0] < time.monotonic() or snapshot[1] != project_id:
            raise ValueError("Preview these records again before importing.")
        result = snapshot[2]
        selected = set(data.selected)
        rows = [row for row in result["records"] if row["sequence"] in selected]
        if len(rows) != len(selected):
            raise ValueError("Select only sequences from this preview.")
        imported = app.state.store.import_records(project_id, rows)
        previews.pop(data.preview_id, None)
        return {**imported, "errors": result["errors"]}

    @app.post("/api/batches")
    async def start_batch(data: BatchInput):
        if live and not data.live_approval:
            raise HTTPException(403, "Explicit approval for the selected live batch is required.")
        selection = app.state.require_workspace(workspace.get())[0] if workspace.get() else app.state.store.settings()
        if live and (not data.selection_revision or data.selection_revision != selection.get("selection_revision")):
            raise ValueError("Notebook verification changed. Review the account and approve the batch again.")
        return {"id": app.state.manager.start(data.project_id, data.ids, expected_profile=data.notebook_profile)}

    def verified_connection():
        from execution_binding import binding
        if not live:
            raise ValueError("Use live mode to verify a Notebook account.")
        if workspace.get():
            return app.state.require_workspace(workspace.get())[0]
        return binding(app.state.store.settings(), required=True)

    @app.get("/api/availability")
    def availability():
        from availability import current
        account = verified_connection()
        with app.state.store.transaction() as db:
            return current(db, account["verified_account"])

    @app.post("/api/availability/review")
    async def review_availability(selection_revision: str, observed: str):
        from availability import current, observe
        app.state.manager.ensure_idle()
        account = verified_connection()
        with app.state.store.transaction() as db:
            info = current(db, account["verified_account"])
        if not info or info["observed"] != observed or account["selection_revision"] != selection_revision:
            raise ValueError("Account or restriction changed. Review the service status again.")
        observe(app.state.store, account, dict(kind="reviewed", message="Operator confirmed availability", reset=None))
        return {"reviewed": True}

    @app.get("/api/notebook/status")
    async def notebook_status():
        return app.state.notebook.status()

    @app.post("/api/notebook/profiles")
    async def notebook_add(data: ProfileInput):
        return {"id": app.state.notebook.rename(data.name)}

    @app.put("/api/notebook/profiles/{key}")
    async def notebook_rename(key: str, data: ProfileInput):
        app.state.notebook.rename(data.name, key)
        return app.state.notebook.status()

    @app.post("/api/notebook/profiles/{key}/select")
    async def notebook_select(key: str):
        app.state.notebook.select(key)
        return app.state.notebook.status()

    @app.post("/api/notebook/switch-account")
    async def switch_account(choice: AccountSwitch):
        app.state.notebook.switch_account(choice)
        return app.state.notebook.status()

    @app.post("/api/notebook/{action}")
    async def notebook_action(action: Literal["test", "verify", "open", "close", "disconnect"]):
        if action == "disconnect":
            app.state.notebook.disconnect()
        elif action == "close":
            await app.state.notebook.stop()
        else:
            app.state.notebook.start(manual=action == "open")
        return app.state.notebook.status()

    @app.post("/api/batches/{action}")
    async def batch_action(action: Literal["pause", "resume", "cancel"]):
        if live and app.state.manager.owner != workspace.get():
            raise HTTPException(403, "Control the batch from its original dashboard.")
        app.state.manager.control(action)
        return {"status": action}

    @app.get("/api/downloads/{job_id}")
    @app.get("/api/projects/{project_id}/downloads/{job_id}")
    def fetch_file(job_id: int, project_id: int | None = None, preview: bool = False):
        rows = app.state.store.rows(
            "SELECT * FROM jobs WHERE id=? AND (? IS NULL OR project_id=?)", (job_id, project_id, project_id),
        )
        path = validated_download(rows[0], live=live) if rows else None
        if path is None:
            raise HTTPException(404, "Completed file is missing or invalid.")
        return FileResponse(path, filename=path.name, media_type="video/mp4",
                            content_disposition_type="inline" if preview and live else "attachment")

    @app.post("/api/projects/{project_id}/downloads/{job_id}/play")
    def play_video(project_id: int, job_id: int):
        jobs = app.state.store.rows("SELECT * FROM jobs WHERE project_id=? AND id=?", (project_id, job_id))
        path = validated_download(jobs[0], live=live) if jobs and live else None
        if not path:
            raise HTTPException(404, "The validated live video is unavailable.")
        try:
            os.startfile(path)
        except (AttributeError, OSError):
            raise HTTPException(500, "Windows could not open the video in the default player.") from None
        return {"opened": True}

    @app.post("/api/projects/{project_id}/open-output")
    def open_output(project_id: int):
        store = app.state.store
        directory = project_output(store.project(project_id), store.settings(), live=live, create=True)
        try:
            os.startfile(directory)
        except (AttributeError, OSError):
            raise HTTPException(500, f"Could not open the folder in File Explorer. Path: {directory}") from None
        return {"path": str(directory)}

    from workspace_api import attach
    attach(app)
    app.mount("/assets", StaticFiles(directory=WEB), name="assets")
    return app


def main():
    parser = argparse.ArgumentParser(description="ContentFlow local dashboard")
    parser.add_argument("--live", action="store_true", help="Enable live capabilities with per-batch approval.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true", help="Open the local dashboard after startup.")
    args = parser.parse_args()
    db = LIVE_DB if args.live else DEMO_DB
    server = uvicorn.Server(uvicorn.Config(create_app(db, live=args.live), host="127.0.0.1",
                                           port=args.port, access_log=False))
    if args.open:
        def open_dashboard():
            until = time.monotonic() + 15
            while not server.started and time.monotonic() < until:
                time.sleep(.1)
            if server.started:
                webbrowser.open(f"http://127.0.0.1:{args.port}/")

        threading.Thread(target=open_dashboard, daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()
