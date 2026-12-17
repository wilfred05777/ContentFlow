import asyncio
import json
import hashlib
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from availability import observe, require_generation, restriction
from download_manager import existing_result, has_video_stream
from execution_binding import binding, check_project, check_binding, record_check
from job_store import DEFAULT_NOTEBOOK_PROFILE, integrity_detail
from output_paths import checked_output_file, project_output, workflow_video_path

LOGGER = logging.getLogger("contentflow.batch")


class JobBlocked(Exception):
    pass


CONTROL_ERRORS = {
    "sourceTitle": "No unique imported website title was available in Sources.",
    "sourceGuide": "The imported title was clicked but Source guide did not open.",
    "guideIdentity": "Source guide did not expose the approved original website URL.",
    "guideContent": "Source guide did not finish loading its summary and article.",
    "focus": "Custom topic was not selected or a suggested topic took over.",
    "generate": "Generate now is missing, disabled or ambiguous. Review the customization dialog.",
    "customize": "No unique customization control for Video Overview in Studio. Default generation was not clicked.",
    "dialog": "The Customize Video Overview dialog did not open or its heading could not be verified.",
    "sourceSelection": "The mapped website is not the only verified selected source. Review the Sources panel.",
    "language": "The requested video language could not be confirmed.",
    "producerNotes": "Review producer notes could not be confirmed off.",
    "topic": "The editable Custom topic field was not found uniquely inside Video Overview.",
    "existingVideo": "An artifact appeared before submission. Resume this notebook to reconcile it.",
    "promptChanged": "The entire original prompt was not preserved. No generation click was issued.",
    "generateLater": "Generate later button unavailable or ambiguous.",
    "rename": "Notebook title field unavailable or ambiguous.",
    "sourcePanel": "Sources panel not found or ambiguous.",
    "webMode": "Web mode could not be verified.",
    "sourceInput": "Source search input not found or ambiguous.",
    "sourceValue": "Source input value verification failed.",
    "sourceSubmit": "Source submission button unavailable or ambiguous.",
    "sourceResults": "Search results did not uniquely identify the intended website.",
    "sourceImport": "Import selected source button unavailable.",
    "sourceAttachment": "Source import did not complete or no unique registered URL was found.",
    "website": "Website URL import dialog unavailable.",
    "studio": "Video Overview customization unavailable.",
    "short": "Short format unavailable.",
    "prompt": "Generation prompt verification failed.",
}


class ControlFailure(JobBlocked):
    def __init__(self, operation, code, count=0, phase="locating"):
        if code == "control" and operation in CONTROL_ERRORS:
            code = operation
        self.diagnostic = dict(operation=operation, expected=code if code in CONTROL_ERRORS else "control",
                               candidates=count, state=phase)
        super().__init__(operation + " - " + CONTROL_ERRORS.get(code, "Required control unavailable or ambiguous."))


class AccountBlocked(JobBlocked):
    pass


def generation_limit(detail):
    return "quota" in (detail or "").lower()


class BatchManager:
    def __init__(self, store, session, *, live=True):
        self.store = store
        self.session = session
        self.live = live
        self.task = None
        self.owner = None
        self.workspace = lambda: None
        self.batch_id = None
        self.gate = asyncio.Event()
        self.gate.set()
        self.submission_lock = asyncio.Lock()
        self.last_action = 0.0
        self.account_block = None
        self.before_start = lambda: None

    def ensure_idle(self):
        if self.task and not self.task.done():
            raise ValueError("Wait for the active browser batch to close.")

    def start(self, project_id, ids, *, expected_profile=None):
        with self.store.transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            prepared = self.prepare_start(db, project_id, ids, expected_profile=expected_profile)
        return self.launch(*prepared)

    def prepare_start(self, db, project_id, ids, *, expected_profile=None):
        self.ensure_idle()
        self.before_start()
        settings = self.store.settings()
        key = self.workspace() if self.live else None
        if self.live and not key and settings.get("notebook_disconnected"):
            raise ValueError("Reconnect the selected Notebook profile first.")
        profile = settings.get("notebook_profile", DEFAULT_NOTEBOOK_PROFILE)
        if key:
            connection, channel = self.require_workspace(key)
            profile = connection["notebook_profile"]
        if self.live and expected_profile is None:
            raise ValueError("Explicitly approve the selected Notebook profile for this live batch.")
        if self.live and expected_profile is not None and expected_profile != profile:
            raise ValueError("The Notebook profile changed. Review and approve the batch with the selected profile.")
        project = self.store.project(project_id)
        settings["batch_size"] = project["default_batch_size"] or settings["batch_size"]
        if len(set(ids)) != len(ids) or not ids:
            raise ValueError("Select distinct jobs.")
        approved = db.execute(
            f"""SELECT w.plan_id,e.snapshot,e.project_id,e.approved_at FROM workflow_jobs w JOIN execution_plans e ON e.id=w.plan_id
                JOIN jobs j ON j.id=w.job_id WHERE j.project_id=? AND w.job_id IN ({','.join('?' for _ in ids)})""",
            (project_id, *ids),
        ).fetchall()
        snapshot = None
        if key and not approved:
            raise ValueError("Only jobs approved in this Chrome workspace can run here.")
        if approved:
            if len(approved) != len(ids) or len({item["plan_id"] for item in approved}) != 1:
                raise ValueError("Select jobs from a single approved plan.")
            snapshot = json.loads(approved[0]["snapshot"])
            check_project(db, project, settings, snapshot, live=self.live)
            if self.live and bool(key) != (snapshot.get("browser_mode") == "companion"):
                raise ValueError("Select the original browser connection for these jobs.")
            if key:
                connection, channel = self.require_workspace(key, snapshot, preview=False)
                settings.update(connection, _channel=channel, _owner=key)
            if self.live and (approved[0]["project_id"] != project_id or not approved[0]["approved_at"]
                              or snapshot.get("project_id") != project_id or not snapshot.get("approved_at")
                              or snapshot.get("verification_status") not in ({"verified"} if key else {"ready", "homepage"})):
                raise ValueError("Missing verified project or account approval. Preserve this job and review its original plan.")
            if self.live and snapshot.get("notebook_profile") != profile:
                raise ValueError("Select the Notebook profile approved for these records.")
            if self.live and snapshot.get("sheet_hash"):
                from quick_video import worksheet_revision, record_hash
                config = snapshot["config"]
                _, sheet, _, _ = worksheet_revision(db, project_id, config["source_id"], config["sheet"])
                if record_hash(sheet) != snapshot["sheet_hash"]:
                    raise ValueError("Approved worksheet changed. Preview again.")
            if snapshot.get("quick_group") and all(record.get("source_hash") for record in snapshot["included"]):
                from quick_video import record_hash, worksheet_revision

                quick = snapshot["quick"]
                _, sheet, edits, _ = worksheet_revision(db, project_id, quick["source_id"], quick["sheet"])
                ids_sql = ",".join("?" for _ in ids)
                pending_rows = {int(job["record_id"]) for job in db.execute(
                    f"SELECT record_id FROM jobs WHERE batch_id IS NULL AND id IN ({ids_sql})", ids)}
                local = {edit["physical_row"]: edit for edit in edits}
                for record in snapshot["included"]:
                    row = record["row"]
                    if row in pending_rows and (row > len(sheet["rows"]) or
                            record_hash([sheet["rows"][row - 1], local.get(row)]) != record["source_hash"]):
                        raise ValueError("An approved source row changed. Review the saved job inputs before starting it.")
            settings.update({key: snapshot["config"][key] for key in ("batch_size", "concurrency")})
            settings["output_dir"] = snapshot["default_output_setting"]
            settings["generate_later"] = bool((snapshot.get("quick") or {}).get("generate_later"))
            settings["filename_template"] = snapshot["config"].get("filename_template", "")
            project.update(prefix=snapshot["project_prefix"], output_dir=snapshot["output_setting"])
        if self.live:
            if snapshot is None:
                check_project(db, project, settings, None, live=True)
            if snapshot is not None:
                if not key:
                    check_binding(snapshot, settings, preview=False)
                bound = {r[0] for r in db.execute(
                    f"SELECT uid FROM production_records WHERE job_id IN ({','.join('?' for _ in ids)})", ids)}
                if len(bound) != len(ids) or not bound.issubset(snapshot.get("selected_record_ids", [])):
                    raise ValueError("The job no longer matches its approved production record. Review the plan.")
                settings["notebook_profile"] = snapshot["notebook_profile"]
                settings["verified_account"] = snapshot["verified_account"]
            else:
                settings.update(binding(settings, required=True))
        directory = project_output(project, settings, live=self.live)
        if self.live:
            for job_id in ids:
                job = db.execute("SELECT output_path,sequence FROM jobs WHERE id=? AND project_id=?",
                                 (job_id, project_id)).fetchone()
                if job and job["output_path"]:
                    path = Path(job["output_path"])
                    if path.parent != directory or not path.name.startswith(f'{job["sequence"]}-{project["prefix"]}-'):
                        raise ValueError("Saved job output differs from the project. Review the original job.")
        if self.live:
            from quick_video import linked_sequences
            linked = linked_sequences(db, project_id, snapshot["worksheet"]) if snapshot and snapshot.get("worksheet") else set()
            for job_id in ids:
                pending = db.execute("""SELECT j.checkpoint, j.sequence_key, w.action FROM jobs j
                    LEFT JOIN workflow_jobs w ON w.job_id=j.id WHERE j.project_id=? AND j.id=?""",
                    (project_id, job_id)).fetchone()
                if pending and pending["action"] != "queue_download" and pending["checkpoint"] in {
                        "pending", "notebook_created", "source_intent", "source_verified"}:
                    if pending["sequence_key"] in linked:
                        raise ValueError("External video linked. Review this job before generation.")
                    require_generation(db, settings["verified_account"])
        # A missing registered output permits only a return to its saved artifact.
        for job_id in ids:
            row = db.execute("SELECT * FROM jobs WHERE id=? AND project_id=?", (job_id, project_id)).fetchone()
            if row and row["status"] == "completed" and row["output_path"] and row["video_title"] and row["notebook_url"]:
                path = checked_output_file(Path(row["output_path"]), live=self.live)
                if not path.exists() and not path.is_symlink() and row["download_status"] == "validated":
                    if self.live and not snapshot and not row["batch_id"]:
                        raise ValueError("Historical download has no approved account. Verify ownership manually.")
                    db.execute("UPDATE jobs SET status='blocked',checkpoint='video_ready' WHERE id=?", (job_id,))
                    self.store._event(db, "missing_download", job_id, row["batch_id"])
        batch = self.store.register_batch(db, project_id, ids, settings["batch_size"],
                                          notebook_profile=profile if self.live else None)
        if self.live:
            record_ids = [row[0] for row in db.execute(
                f"""SELECT COALESCE(r.uid, 'job:' || j.id) FROM jobs j
                    LEFT JOIN production_records r ON r.job_id=j.id
                    WHERE j.project_id=? AND j.id IN ({','.join('?' for _ in ids)}) ORDER BY j.id""",
                (project_id, *ids))]
            approval = dict(project_id=project_id, prefix=project["prefix"], job_ids=ids, selected_record_ids=record_ids,
                            output_dir=str(directory), batch_size=settings["batch_size"],
                            concurrency=settings["concurrency"], approved_at=datetime.now(timezone.utc).isoformat(),
                            **(connection if key else binding(settings, required=True)))
            self.store._event(db, "execution_approval", batch=batch, detail=json.dumps(approval))
        return batch, project, ids, settings

    def launch(self, batch, project, ids, settings):
        self.batch_id = batch
        self.owner = settings.get("_owner")
        self.account_block = None
        self.last_action = 0.0
        self.gate.set()
        self.task = asyncio.create_task(self.run(batch, project, ids, settings))
        return batch

    def control(self, action):
        if not self.task or self.task.done():
            raise ValueError("No active batch.")
        if action == "pause":
            self.gate.clear()
            self.store.batch_status(self.batch_id, "paused")
        elif action == "resume":
            self.store.batch_status(self.batch_id, "running")
            self.gate.set()
        elif action == "cancel":
            self.task.cancel()
            self.store.batch_status(self.batch_id, "cancelled")
            self._unfinished(self.batch_id, "cancelled", "Cancelled by operator.")
        else:
            raise ValueError("Unknown batch action.")

    def _unfinished(self, batch, status, detail):
        for job in self.store.rows("SELECT id,status FROM jobs WHERE batch_id=?", (batch,)):
            if job["status"] not in {"completed", "blocked", "cancelled", "failed"}:
                self.store.transition(job["id"], status, error=detail)

    async def mutate(self, settings, action):
        async with self.submission_lock:
            await self.gate.wait()
            wait = self.last_action + settings["pacing_seconds"] - asyncio.get_running_loop().time()
            if wait > 0:
                await asyncio.sleep(wait)
            await self.gate.wait()
            if self.account_block:
                raise JobBlocked(self.account_block)
            try:
                return await action()
            except AccountBlocked as error:
                self.account_block = str(error)
                raise
            finally:
                self.last_action = asyncio.get_running_loop().time()

    async def run(self, batch, project, ids, settings):
        def restrict(message):
            if not self.account_block:
                self.account_block = "Generation quota reached. Check provider availability."
            if not settings.get("_limit_recorded"):
                info = restriction(message) or dict(kind="video", message="Generation quota reached", reset=None)
                observe(self.store, settings, info, batch)
                settings["_limit_recorded"] = True

        settings["_restrict"] = restrict
        limit = asyncio.Semaphore(min(settings["concurrency"], settings["batch_size"]))
        try:
            session = self.session
            if settings.get("browser_mode") == "companion":
                from companion_execution import companion_session
                session = companion_session
            async with session(settings) as browser:
                async def run_one(job_id):
                    async with limit:
                        await self.gate.wait()
                        try:
                            if self.account_block and not generation_limit(self.account_block):
                                raise JobBlocked(self.account_block)
                            async with browser.job_page() as page:
                                await self.process(job_id, project, page, settings)
                        except AccountBlocked as error:
                            if generation_limit(str(error)):
                                restrict(str(error))
                            self.account_block = str(error)
                            self.store.transition(job_id, "blocked", error=str(error))
                        except ControlFailure as error:
                            from notebook_workflow import notebook_url
                            record = dict(error.diagnostic, job_id=job_id, reason=str(error),
                                          notebook_url=notebook_url(self.store.job(job_id)["notebook_url"] or ""))
                            with self.store.transaction() as db:
                                self.store._event(db, "control_diagnostic", job_id, batch, json.dumps(record))
                            self.store.transition(job_id, "blocked", error=str(error))
                        except JobBlocked as error:
                            self.store.transition(job_id, "blocked", error=str(error))
                        except sqlite3.IntegrityError as error:
                            detail = integrity_detail(error) or "The job failed a database integrity check."
                            LOGGER.warning("Job persistence rejected batch=%d job=%d code=%s detail=%s",
                                           batch, job_id, error.sqlite_errorname, detail)
                            self.store.transition(job_id, "blocked", error=detail)
                        except Exception as error:
                            self.store.transition(job_id, "failed", error=f"Operation failed ({type(error).__name__}).")

                async with asyncio.TaskGroup() as group:
                    for job_id in ids:
                        group.create_task(run_one(job_id))
            if self.account_block and self.live and not generation_limit(self.account_block):
                self.invalidate_account(settings, self.account_block)
            self.store.batch_status(batch, "blocked" if self.account_block else "finished")
        except asyncio.CancelledError:
            self._unfinished(batch, "cancelled", "Cancelled by operator.")
            self.store.batch_status(batch, "cancelled")
            raise
        except Exception as error:
            detail = str(error) if isinstance(error, JobBlocked) else f"Browser session failed ({type(error).__name__})."
            if self.live and generation_limit(detail):
                restrict(detail)
            elif self.live:
                self.invalidate_account(settings, detail)
            self._unfinished(batch, "blocked", detail)
            self.store.batch_status(batch, "blocked")

    def invalidate_account(self, settings, detail):
        reason = "capacity" if "capacity" in detail.lower() else "quota" if "quota" in detail.lower() else "blocked"
        if settings.get("_channel"):
            channel = settings["_channel"]
            channel.block = channel.block or reason
            channel.invalidate("Resolve the restriction and reconnect the browser.")
        else:
            record_check(self.store, settings["notebook_profile"], reason)

    async def process(self, job_id, project, page, settings):
        job = self.store.job(job_id)
        stage = job["checkpoint"]

        def save(status, checkpoint=None, **fields):
            self.store.transition(job_id, status, checkpoint=checkpoint, **fields)

        def events(*names):
            with self.store.transaction() as db:
                for name in names:
                    self.store._event(db, name, job_id, self.batch_id)

        imported = False
        def record_stages(*names):
            nonlocal imported
            if "source_title_found" in names or "source_guide_opened" in names:
                imported = True
                events("source_imported", *names)
            else:
                events(*names)

        page.record_stages = record_stages
        save("validating", attempts=job["attempts"] + 1)
        notebook = job["notebook_url"]
        workflow_jobs = self.store.rows("SELECT action,record FROM workflow_jobs WHERE job_id=?", (job_id,))
        if notebook:
            save("opening_notebook")
        if stage in {"video_ready", "downloading", "downloaded"} and notebook and job["video_title"]:
            if not job["output_path"] or not checked_output_file(Path(job["output_path"]), live=self.live).exists():
                await (page.open if self.live else getattr(page, "open_existing", page.open))(notebook)
            await self.save_video(job, project, page, settings, job["video_title"], save)
            return
        if workflow_jobs and workflow_jobs[0]["action"] == "queue_download":
            expected = json.loads(workflow_jobs[0]["record"])["inputs"].get("title")
            await (page.open if self.live else getattr(page, "open_existing", page.open))(notebook)
            options = {"existing_only": True, "expected_title": expected} if self.live else {}
            title = await page.wait_video(lambda: None, self.gate, **options)
            if not title or (expected and title != expected):
                raise JobBlocked("The intended completed artifact could not be uniquely verified.")
            await self.save_video(job, project, page, settings, title, save)
            return
        def check_external():
            from production import job_has_external_video
            with self.store.transaction() as db:
                if job_has_external_video(db, job_id):
                    raise JobBlocked("External video linked. Review the worksheet and existing notebook before generation.")

        if stage in {"pending", "notebook_created", "source_intent", "source_verified"}:
            check_external()
        if notebook:
            open_notebook = page.open
            if stage == "pending" and not self.live:
                open_notebook = getattr(page, "open_existing", open_notebook)
            await open_notebook(notebook)
            if stage in {"pending", "source_verified"}:
                if not await page.verify_source(job["blog_url"]):
                    raise JobBlocked("The supplied notebook does not show the exact source. Verify it manually before generation.")
                if not imported:
                    events("source_imported")
                save("source_verified", "source_verified")
                stage = "source_verified"
        elif stage != "pending":
            raise JobBlocked("Notebook creation outcome is uncertain. Reconcile manually before retrying.")
        else:
            async def create():
                save("opening_notebook")
                await page.prepare_create()
                await page.check_account(creating=True)
                save("validating", "notebook_intent")
                url = await page.create()
                save("notebook_created", "notebook_created", notebook_url=url)
                return url

            notebook = await self.mutate(settings, create)
            stage = "notebook_created"

        if stage == "notebook_created":
            async def source():
                await page.check_account()
                route = await page.prepare_source(job["blog_url"])
                if route == "observing":
                    return
                save("source_importing", "source_intent")
                await page.submit_source()

            await self.mutate(settings, source)
            stage = "source_intent"
        if stage == "source_intent":
            if not await page.verify_source(job["blog_url"]):
                raise JobBlocked("Source outcome is uncertain. Verify the imported URL in the existing notebook.")
            if not imported:
                events("source_imported")
            save("source_verified", "source_verified")
            stage = "source_verified"

        if stage == "source_verified":
            async def generate():
                await page.check_account(generating=True)
                if await page.has_video():
                    save("generating", "generation_intent", video_status="existing_artifact")
                    return
                if self.live:
                    page.video_language = settings.get("video_language") or ("English" if project["prefix"] == "FBE" else None)
                if not getattr(page, "optional_notebook_title", False):
                    await page.rename(f"{job['sequence']}-{project['prefix']}")
                await page.prepare_short(job["prompt"])
                await page.check_account(generating=True)
                if self.account_block:
                    raise JobBlocked(self.account_block)
                check_external()
                await self.gate.wait()
                if self.account_block:
                    raise JobBlocked(self.account_block)
                save("awaiting_artifact", "generation_intent", video_status="submission_unconfirmed")
                await page.submit_generation()
                events("generate_later_clicked" if settings.get("generate_later") else "generate_now_clicked")
                return True

            submitted = await self.mutate(settings, generate)
        else:
            submitted = False

        await self.gate.wait()
        if stage in {"video_ready", "downloading", "downloaded"}:
            title = job["video_title"]
        else:
            observed_generating = False

            def confirm():
                nonlocal submitted
                if submitted:
                    save("generation_submitted", "generation_submitted", video_status="submitted")
                    submitted = False

            def generating():
                nonlocal observed_generating
                confirm()
                if not observed_generating:
                    save("generating", video_status="generating")
                    observed_generating = True

            title = await page.wait_video(generating, self.gate)
            if title:
                confirm()
        if not title:
            raise JobBlocked("No uniquely identified video is ready. Existing submission will not be repeated.")
        await self.save_video(job, project, page, settings, title, save)

    async def save_video(self, job, project, page, settings, title, save):
        if job["video_title"] and job["video_title"] != title:
            raise JobBlocked("The verified artifact title differs from the saved title.")
        save("video_ready", "video_ready", video_title=title, video_status="ready")
        await self.gate.wait()
        if job["output_path"]:
            target = checked_output_file(Path(job["output_path"]), live=self.live)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.is_symlink() or (target.exists() and existing_result(target) != "video_already_present"):
                raise JobBlocked("Invalid or partial MP4. Move the conflicting file aside before retrying.")
        else:
            directory = project_output(project, settings, live=self.live, create=True)
            target = workflow_video_path(job["sequence"], title, project["prefix"], directory,
                                         settings.get("filename_template", ""))
            if target.exists() or target.is_symlink():
                raise JobBlocked("The output filename already exists. Choose another output directory or template.")
        save("downloading", "downloading", download_status="downloading", output_path=str(target))
        if not target.exists():
            await page.download(title, target)
        elif not job["output_path"]:
            raise JobBlocked("Another file appeared at the destination. Review it before retrying.")
        save("validating_video", download_status="validating")
        if existing_result(target) != "video_already_present":
            raise JobBlocked("The saved file could not be validated as an MP4.")
        if self.live and not await asyncio.to_thread(has_video_stream, target):
            raise JobBlocked("MP4 video track could not be verified. Inspect the file before retrying.")

        def checksum():
            with target.open("rb") as stream:
                return hashlib.file_digest(stream, "sha256").hexdigest()
        digest = await asyncio.to_thread(checksum) if self.live else checksum()
        previous = self.store.rows("SELECT detail FROM events WHERE job_id=? AND status='sha256' ORDER BY id DESC LIMIT 1",
                                   (job["id"],))
        if previous and digest != previous[0]["detail"]:
            raise JobBlocked("Recovered video checksum differs. Review this file manually.")
        with self.store.transaction() as db:
            self.store._event(db, "sha256", job["id"], self.batch_id, digest)
        save("downloaded", "downloaded", output_path=str(target), file_size=target.stat().st_size,
             downloaded_at=datetime.now(timezone.utc).isoformat(), download_status="validated")
        save("completed", "downloaded")
