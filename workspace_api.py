"""Dashboard endpoints for project-scoped data and workflow versions."""
import hashlib
from companion import READ_ONLY, workspace
from datetime import UTC, datetime
from execution_binding import binding, check_binding, check_project
import unicodedata
import json
import logging
import sqlite3
from itertools import zip_longest
from pathlib import PureWindowsPath
from uuid import uuid4
from urllib.parse import unquote

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field

from datasets import MAX_FILE, bounds, cell, letter, read_upload, selected_cells
from job_store import DEFAULT_NOTEBOOK_PROFILE, integrity_detail, index_sheet
from production import ledger, activity, production_csv, reconcile
from sheets_source import public_sheet
from notebook_workflow import notebook_identity
from quick_video import (QuickConfig, QuickStart, RecordEdit, RecordSelection, annotate, external_video, linked_sequences,
                         partition_rows, profile, record_hash, record_page, worksheet_jobs, worksheet_revision)
from sheets_source import discover, fetch_worksheets, spreadsheet_identity
from workflows import ACTIONS, OPERATORS, TEMPLATES, Workflow, execution_preview, suggest

LOGGER = logging.getLogger("contentflow.registration")


def matching_projects(db, source_id, project_id):
    return [row[0] for row in db.execute("""
        SELECT p.name FROM data_sources s JOIN projects p ON p.id=s.project_id
        WHERE s.fingerprint=(SELECT fingerprint FROM data_sources WHERE id=? AND project_id=?)
          AND s.project_id<>? ORDER BY p.id""", (source_id, project_id, project_id))]


def queue_index(db, project_id, snapshot):
    notebooks = {identity for row in db.execute("SELECT notebook_url FROM jobs WHERE notebook_url IS NOT NULL")
                 if (identity := notebook_identity(row["notebook_url"]))}
    quick = snapshot.get("quick")
    known_rows = set(worksheet_jobs(db, project_id, quick["source_id"], quick["sheet"])) if quick else set()
    return notebooks, known_rows


def enqueue(db, project_id, plan_id, snapshot, *, job_ids=None, index=None, review=False):
    queue = next((action for action in snapshot["actions"] if action.startswith("queue_")), None)
    if queue is None:
        return {"inserted": 0, "duplicates": 0, "audited": len(snapshot["included"]) + len(snapshot["invalid"])}
    notebooks, known_rows = index if index is not None else queue_index(db, project_id, snapshot)
    inserted = 0
    for record in snapshot["included"]:
        data = record["inputs"]
        canonical = (data.get("notebook_url") or "").strip() or None
        existing = db.execute(
            "SELECT id,record_id,blog_keyword,blog_url,prompt,notebook_url FROM jobs WHERE project_id=? AND sequence_key=?",
            (project_id, int(data["sequence"])),
        ).fetchone()
        if existing is not None:
            expected = (data.get("label", ""), data.get("source_url", ""), data.get("prompt", ""))
            if tuple(existing)[2:5] != expected or (canonical and existing["notebook_url"] != canonical):
                raise ValueError(f"Sequence {data['sequence']} is already registered for this project with different inputs.")
            linked = db.execute("SELECT action,record FROM workflow_jobs WHERE job_id=?", (existing["id"],)).fetchone()
            if linked and (linked["action"] != queue or json.loads(linked["record"])["inputs"] != data):
                raise ValueError(f"Sequence {data['sequence']} was already queued with different workflow inputs.")
            if job_ids is not None:
                raise ValueError(f"Sequence {data['sequence']} is already registered for this project. Refresh records and review the job.")
            continue
        if record["row"] in known_rows:
            raise ValueError(f"Worksheet row {record['row']} already has a job. Use Refresh records, then Review job.")
        identity = notebook_identity(canonical)
        if identity and identity in notebooks:
            raise ValueError(f"The notebook for sequence {data['sequence']} is already associated with another job.")
        if review:
            if identity:
                notebooks.add(identity)
            known_rows.add(record["row"])
            continue
        try:
            cursor = db.execute(
                """INSERT INTO jobs(project_id,record_id,sequence,sequence_key,blog_keyword,blog_url,prompt,notebook_url)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (project_id, str(record["row"]), data["sequence"], int(data["sequence"]), data.get("label", ""),
                 data.get("source_url", ""), data.get("prompt", ""), canonical),
            )
        except sqlite3.IntegrityError as error:
            LOGGER.warning("Job registration rejected project=%d row=%d sequence=%s code=%s",
                           project_id, record["row"], data["sequence"], error.sqlite_errorname)
            detail = integrity_detail(error) or "Job registration failed a database integrity check."
            raise HTTPException(409, f"Row {record['row']}, sequence {data['sequence']}. {detail}") from None
        db.execute("INSERT INTO workflow_jobs VALUES (?,?,?,?)",
                   (cursor.lastrowid, plan_id, queue, json.dumps(record)))
        config = snapshot["config"]
        db.execute("""UPDATE production_records SET job_id=? WHERE source_id=? AND sheet=?
                      AND physical_row=? AND job_id IS NULL""",
                   (cursor.lastrowid, config["source_id"], config["sheet"], record["row"]))
        if job_ids is not None:
            job_ids.append(cursor.lastrowid)
        if identity:
            notebooks.add(identity)
        if snapshot.get("quick"):
            known_rows.add(record["row"])
        inserted += 1
    return {"inserted": inserted, "duplicates": len(snapshot["included"]) - inserted}


class Instruction(BaseModel):
    text: str = Field(max_length=4000)


class GoogleSource(BaseModel):
    url: str = Field(max_length=2048)
    gid: int | None = Field(default=None, ge=0)
    gids: list[int] = Field(default_factory=list, max_length=10)
    use_for_project: bool = False
    public: bool = False


def counts(sheet, start=None):
    rows = sheet["rows"]
    start = sheet["start"] if start is None else start
    populated = sum(any(value not in ("", None) for value in row) for row in rows)
    records = sum(any(value not in ("", None) for value in row) for row in rows[start - 1:])
    return {**sheet["summary"], "populated_rows": populated, "populated_records": records,
            "blank_rows": len(rows) - populated, "header_or_skipped_rows": populated - records}


def register_google(store, project_id, url, name, sheets, *, use_for_project=False):
    identity, _ = spreadsheet_identity(url)
    canonical = f"https://docs.google.com/spreadsheets/d/{identity}/edit"
    with store.transaction() as db:
        db.execute("BEGIN IMMEDIATE")
        current = db.execute("""SELECT s.id,s.sheets FROM google_sources g JOIN data_sources s ON s.id=g.source_id
                                WHERE g.project_id=? AND g.spreadsheet_id=?""", (project_id, identity)).fetchone()
        existing = {}
        source_id = None
        if current:
            source_id = current["id"]
            existing = {sheet["gid"]: sheet for sheet in json.loads(current["sheets"])}
        else:
            legacy = db.execute("SELECT id,link,sheets FROM data_sources WHERE project_id=? AND kind='Google Sheets' ORDER BY id",
                                (project_id,))
            for source in legacy:
                try:
                    matches = spreadsheet_identity(source["link"] or "")[0] == identity
                except ValueError:
                    matches = False
                if matches:
                    source_id = source_id or source["id"]
                    for sheet in json.loads(source["sheets"]):
                        existing[sheet["gid"]] = sheet
        previous = existing.copy()
        chosen = [sheet["gid"] for sheet in sheets]
        for sheet in sheets:
            existing[sheet["gid"]] = sheet
        payload = json.dumps(list(existing.values()))
        if len(payload) > 20_000_000:
            raise ValueError("Stored worksheet data exceeds 20 MB for this spreadsheet.")
        if source_id is None:
            cursor = db.execute("""INSERT INTO data_sources(project_id,name,kind,fingerprint,sheets,link)
                                   VALUES (?,?,'Google Sheets',?,?,?)""",
                                (project_id, name, "google:" + identity, payload, canonical))
            source_id = cursor.lastrowid
        else:
            db.execute("UPDATE data_sources SET name=?,sheets=?,link=? WHERE id=?",
                       (name, payload, canonical, source_id))
        for sheet in sheets:
            idx = list(existing).index(sheet["gid"])
            old = previous.get(sheet["gid"])
            if old:
                reconcile(db, source_id, idx, old, sheet, url)
            else:
                index_sheet(db, source_id, idx, sheet, url)
        db.execute("""INSERT INTO google_sources(project_id,spreadsheet_id,source_id) VALUES (?,?,?)
                      ON CONFLICT(project_id,spreadsheet_id) DO UPDATE SET refreshed_at=CURRENT_TIMESTAMP""",
                   (project_id, identity, source_id))
        if use_for_project:
            db.execute("UPDATE projects SET spreadsheet=?,worksheet=? WHERE id=?",
                       (canonical + "#gid=" + str(chosen[0]), sheets[0]["name"], project_id))
        return {"id": source_id, "name": name, "worksheets": [{"name": existing[gid]["name"], "gid": gid,
                "index": list(existing).index(gid)} for gid in chosen]}


class ClientDocument(BaseModel):
    document: str = Field(max_length=16000)


class GoogleConsent(BaseModel):
    identify: bool = False
    replace: bool = False


def attach(app):
    def store():
        return app.state.store

    @app.get("/api/workspace/{project_id}/production")
    def production(project_id: int, worksheet: str = "", account: str = "", day: str = "",
                   batch: str = "", status: str = "", export: bool = False, page: int = 1):
        rows = list(ledger(store(), project_id))
        from dashboard import validated_download
        for r in rows:
            if r["status"] == "completed" and not validated_download(r, live=app.state.manager.live):
                r.update(status="recovery_required", tags=["recovery_required", "manual"])
                if r.get("external_video") or r.get("manual_completion"):
                    r["tags"].append("external")
        selected = [r for r in rows if (not worksheet or r["worksheet"] == worksheet)
                    and (not account or r.get("profile") == account)
                    and (not day or (r.get("downloaded_at") or r.get("updated_at") or "")[:10] == day)
                    and (not batch or str(r.get("batch_id")) == batch)
                    and (not status or status in r["tags"] or status == r["status"])]
        if export:
            return Response(production_csv(selected), media_type="text/csv",
                            headers={"Content-Disposition": "attachment; filename=production.csv"})
        counts = {k: sum(k in r["tags"] for r in selected) for k in
                  ("ready", "pending", "running", "generating", "downloaded", "completed", "failed", "blocked")}
        finished = sum("external" in r["tags"] or "completed" in r["tags"] for r in selected)
        if any("external" in r["tags"] for r in selected):
            counts["external"] = sum("external" in r["tags"] for r in selected)
        pages = max(1, (len(selected)+49)//50)
        page = min(pages, max(1, page))
        progress = dict(queued=sum(r["status"] == "queued" for r in selected),
                        ready_to_download=sum(r["status"] != "completed" and r.get("checkpoint") in
                                              {"video_ready","downloading","downloaded"} for r in selected),
                        remaining=len(selected)-finished,
                        completion=f"{100*finished/max(1,len(selected)):.1f}%")
        statuses = {r["status"] for r in rows}
        if any("external" in r["tags"] for r in rows):
            statuses.add("external")
        accounts = {r["profile"]:r["account"] for r in rows if r.get("profile")}
        return dict(progress=progress, accounts=[dict(profile=k,account=v) for k,v in accounts.items()],
                    counts=dict(total=len(selected), **counts), rows=selected[(page-1)*50:page*50],
                    worksheets=sorted({r["worksheet"] for r in rows}), page=page, pages=pages,
                    statuses=sorted(statuses), activity=activity(store(), day))

    def dataset(project_id, source_id, index):
        rows = store().rows("SELECT name,sheets FROM data_sources WHERE project_id=? AND id=?", (project_id, source_id))
        if not rows:
            raise ValueError("Select a source in this project.")
        sheets = json.loads(rows[0]["sheets"])
        if not 0 <= index < len(sheets):
            raise ValueError("Select an available worksheet.")
        return rows[0]["name"], sheets[index]

    @app.get("/api/workspace/options")
    def options():
        return dict(actions=ACTIONS, templates=TEMPLATES, operators=OPERATORS)

    @app.post("/api/workspace/suggest")
    def suggestions(data: Instruction):
        return suggest(data.text)

    @app.get("/api/google/status")
    def google_status():
        return app.state.google.status()

    @app.put("/api/google/client")
    def google_client(data: ClientDocument):
        app.state.manager.ensure_idle()
        try:
            document = json.loads(data.document)
        except ValueError:
            raise ValueError("Choose a valid Google Desktop OAuth JSON file.") from None
        app.state.google.configure(document)
        return app.state.google.status()

    @app.post("/api/google/connect")
    async def google_connect(data: GoogleConsent, request: Request):
        app.state.manager.ensure_idle()
        host = request.headers["host"]
        port = int(host.rsplit(":", 1)[1]) if ":" in host else 80
        app.state.google.begin(port, identify=data.identify, replace=data.replace)
        return app.state.google.status()

    @app.post("/api/google/disconnect")
    def google_disconnect():
        app.state.manager.ensure_idle()
        app.state.google.disconnect()
        return app.state.google.status()

    @app.post("/api/google/cancel")
    def google_cancel():
        app.state.google.cancel()
        return app.state.google.status()

    @app.post("/api/google/test")
    def google_test():
        app.state.google.access_token(force_refresh=True)
        return app.state.google.status()

    @app.get("/api/google/callback")
    def google_callback(state: str = "", code: str = "", error: str = ""):
        return PlainTextResponse(app.state.google.callback(state, code, error))

    @app.get("/api/workspace/{project_id}/sources")
    def sources(project_id: int):
        rows = store().rows("""SELECT s.id,s.name,s.kind,s.sheets,s.link,g.refreshed_at,g.spreadsheet_id
                               FROM data_sources s LEFT JOIN google_sources g ON g.source_id=s.id
                               WHERE s.project_id=? ORDER BY s.id""", (project_id,))
        registered = {row["spreadsheet_id"] for row in rows if row["spreadsheet_id"]}
        visible = []
        for row in rows:
            if row["kind"] == "Google Sheets" and not row["spreadsheet_id"]:
                try:
                    if spreadsheet_identity(row["link"] or "")[0] in registered:
                        continue
                except ValueError:
                    pass
            times = {r["sheet"]: r for r in store().rows(
                "SELECT sheet,imported_at,refreshed_at FROM worksheet_settings WHERE source_id=?", (row["id"],))}
            visible.append({**row, "sheets": [{**{key: sheet[key] for key in ("name", "width", "header", "start")},
                                            "gid": sheet.get("gid"), "public": sheet.get("public", False), "summary": counts(sheet), **times.get(i, {})}
                                           for i, sheet in enumerate(json.loads(row["sheets"]))]})
        return visible

    @app.post("/api/workspace/{project_id}/google/discover")
    def google_discover(project_id: int, data: GoogleSource):
        store().project(project_id)
        app.state.google.require_live()
        if data.public:
            try:
                name, sheets = public_sheet(data.url)
                tab = sheets[0]
                return dict(name=name, gid=tab["gid"], public=True,
                            worksheets=[dict(sheetId=tab["gid"], title=tab["name"])])
            except ValueError:
                if not app.state.google.status().get("read"):
                    raise ValueError("Public CSV unavailable. Check the worksheet URL and gid, or connect Google Sheets for private access.") from None
        name, gid, tabs = discover(data.url, app.state.google)
        return dict(name=name, gid=gid, worksheets=tabs)

    def read_google(project_id, data):
        store().project(project_id)
        app.state.google.require_live()
        if data.public:
            return public_sheet(data.url, data.gids)
        return fetch_worksheets(data.url, data.gids or ([data.gid] if data.gid is not None else []), app.state.google)

    @app.post("/api/workspace/{project_id}/google/preview")
    def google_preview(project_id: int, data: GoogleSource):
        name, sheets = read_google(project_id, data)
        return dict(name=name, worksheets=[dict(name=sheet["name"], gid=sheet["gid"], counts=counts(sheet),
                                                 rows=[[value[:300] if isinstance(value, str) else value for value in row[:12]]
                                                       for row in sheet["rows"][:5]]) for sheet in sheets])

    @app.post("/api/workspace/{project_id}/google")
    def google_read(project_id: int, data: GoogleSource):
        name, sheets = read_google(project_id, data)
        return register_google(store(), project_id, data.url, name, sheets, use_for_project=data.use_for_project)

    @app.post("/api/workspace/{project_id}/uploads")
    async def upload(project_id: int, request: Request):
        from starlette.concurrency import run_in_threadpool

        path = PureWindowsPath(unquote(request.headers.get("x-filename", "")))
        name = path.name
        if (not name or len(name) > 255 or str(path) != name
                or any(unicodedata.category(char) == "Cc" for char in name)):
            raise ValueError("Provide a valid file name.")
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > MAX_FILE:
                raise ValueError("Each file must be at most 5 MB.")
            raw.extend(chunk)

        def persist():
            store().project(project_id)
            fingerprint = hashlib.sha256(raw).hexdigest()
            sheets = read_upload(path.suffix.lower(), raw)
            with store().transaction() as db:
                cursor = db.execute(
                    """INSERT INTO data_sources(project_id,name,kind,fingerprint,sheets,original) VALUES (?,?,?,?,?,?)
                       ON CONFLICT(project_id,fingerprint) DO NOTHING""",
                    (project_id, name, path.suffix.lower()[1:], fingerprint, json.dumps(sheets), raw),
                )
                saved = db.execute("SELECT id FROM data_sources WHERE project_id=? AND fingerprint=?",
                                   (project_id, fingerprint)).fetchone()
                if cursor.rowcount:
                    for idx, sheet in enumerate(sheets):
                        index_sheet(db, saved["id"], idx, sheet)
                return dict(id=saved["id"], duplicate=not cursor.rowcount)

        try:
            return await run_in_threadpool(persist)
        except ValueError as error:
            return JSONResponse({"detail": str(error)}, status_code=400)

    def matching_rows(sheet, search):
        query = search.casefold()
        return [i for i, values in enumerate(sheet["rows"], 1)
                if not query or any(query in str(v).casefold() for v in values if v is not None)]

    @app.get("/api/workspace/{project_id}/matches/{source_id}/{index}")
    def matches(project_id: int, source_id: int, index: int, search: str = ""):
        _, sheet = dataset(project_id, source_id, index)
        runs = []
        for number in matching_rows(sheet, search):
            if runs and number == runs[-1][1] + 1:
                runs[-1][1] = number
            else:
                runs.append([number, number])
        target = ",".join(str(a) if a == b else f"{a}:{b}" for a, b in runs)
        if not target or len(runs) > 200 or len(target) > 2000:
            raise ValueError("Search must match rows expressible in at most 200 separate ranges.")
        return {"target": target}

    @app.get("/api/workspace/{project_id}/sources/{source_id}/{index}")
    def explore(project_id: int, source_id: int, index: int, target: str = "*", search: str = "",
                sort: int = 0, reverse: bool = False, page: int = 0, header: int | None = None, start: int | None = None):
        name, sheet = dataset(project_id, source_id, index)
        h, w = len(sheet["rows"]), sheet["width"]
        header = sheet["header"] if header is None else header
        if not 0 <= header <= h or not 0 <= sort <= w or page < 0 or len(target) > 2000:
            raise ValueError("Invalid worksheet view settings.")
        if start is not None and not 1 <= start <= h + 1:
            raise ValueError("First data row is outside the worksheet.")
        selection = set() if target == "none" else selected_cells(bounds(target, h, w))
        matches = matching_rows(sheet, search)
        if sort:
            matches.sort(key=lambda i: cell(sheet, i, sort).casefold(), reverse=reverse)
        page_rows = matches[page * 50:page * 50 + 50]
        return dict(name=name, sheet=sheet["name"], header=header, start=sheet["start"],
                    candidates=sheet["candidates"], summary=counts(sheet, start), total=len(matches), page=page,
                    columns=[{"letter": letter(c), "label": cell(sheet, header, c) if header else ""}
                             for c in range(1, w + 1)],
                    rows=[dict(row=i, values=sheet["rows"][i - 1],
                               selected=[c for c in range(1, w + 1) if (i, c) in selection],
                               details={letter(c): sheet["details"][f"{letter(c)}{i}"] for c in range(1, w + 1)
                                        if f"{letter(c)}{i}" in sheet["details"]}) for i in page_rows],
                    selected=dict(rows=len({r for r, _ in selection}), columns=len({c for _, c in selection}),
                                  cells=len(selection)))

    @app.get("/api/workspace/{project_id}/workflows")
    def workflows(project_id: int):
        rows = store().rows("""SELECT w.* FROM workflow_versions w WHERE project_id=? AND version=(
                             SELECT MAX(v.version) FROM workflow_versions v WHERE v.project_id=w.project_id
                             AND v.workflow=w.workflow) ORDER BY w.id DESC""", (project_id,))
        return [{**row, "config": json.loads(row["config"])} for row in rows]

    @app.post("/api/workspace/{project_id}/workflow")
    def save(project_id: int, data: Workflow, workflow: str | None = None):
        dataset(project_id, data.source_id, data.sheet)
        with store().transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT MAX(version) FROM workflow_versions WHERE project_id=? AND workflow=?",
                             (project_id, workflow)).fetchone()
            if workflow and row[0] is None:
                raise ValueError("Workflow was not found in this project.")
            version, workflow = (row[0] or 0) + 1, workflow or uuid4().hex
            db.execute("INSERT INTO workflow_versions(project_id,workflow,version,config) VALUES (?,?,?,?)",
                       (project_id, workflow, version, data.model_dump_json()))
        return dict(workflow=workflow, version=version)

    @app.post("/api/workspace/{project_id}/plan")
    def preview(project_id: int, data: Workflow, workflow: str | None = None, version: int | None = None):
        return prepare_plan(project_id, data, workflow, version)

    def prepare_plan(project_id, data, workflow=None, version=None, quick=None):
        if quick is None:
            name, sheet = dataset(project_id, data.source_id, data.sheet)
            edits = []
        else:
            with store().transaction() as db:
                name, sheet, edits, revision = worksheet_revision(db, project_id, data.source_id, data.sheet)
        changed = {edit["physical_row"]: edit for edit in edits}
        applied = {row: json.loads(edit["changes"]) for row, edit in changed.items()
                   if row <= len(sheet["rows"]) and record_hash(sheet["rows"][row - 1]) == edit["original_hash"]}
        project = store().project(project_id)
        snapshot = execution_preview(data, sheet, project, overrides=applied)
        snapshot["worksheet_gid"] = sheet.get("gid")
        from output_paths import project_output
        output = {**project, "output_dir": data.output_dir or project["output_dir"]}
        settings = store().settings()
        snapshot["output_dir"] = str(project_output(output, settings, live=app.state.manager.live))
        snapshot["output_setting"] = output["output_dir"]
        snapshot["filename_template"] = data.filename_template or "{sequence}-{prefix}-{title}.mp4"
        snapshot["default_output_setting"] = settings["output_dir"]
        snapshot["project_prefix"] = project["prefix"]
        if workflow and version:
            saved = store().rows("""SELECT config FROM workflow_versions WHERE project_id=? AND workflow=? AND version=?""",
                                 (project_id, workflow, version))
            if saved and json.loads(saved[0]["config"]) == data.model_dump():
                snapshot.update(workflow=workflow, version=version)
        snapshot.update(source=name, id=uuid4().hex, project_id=project_id, project_name=project["name"])
        if app.state.manager.live:
            key = workspace.get()
            snapshot.update(app.state.workspace_binding(key) if key else binding(settings))
        with store().transaction() as db:
            if any(action.startswith("queue_") for action in snapshot["actions"]):
                check_project(db, project, settings, snapshot, live=app.state.manager.live)
            snapshot["other_projects"] = matching_projects(db, data.source_id, project_id)
            if quick is None:
                identities = dict(db.execute("SELECT physical_row,uid FROM production_records WHERE source_id=? AND sheet=?",
                                             (data.source_id, data.sheet)))
                for item in snapshot["included"]:
                    item["uid"] = identities.get(item["row"])
                snapshot["sheet_hash"] = record_hash(sheet)
        if quick is not None:
            snapshot["revision"] = revision
            for record in snapshot["included"] + snapshot["invalid"]:
                row = record["row"]
                if quick.metadata:
                    from datasets import cell
                    from spreadsheet_reader import column_index
                    record["metadata"] = {key: cell(sheet, row, column_index(col) + 1)
                                          for key, col in quick.metadata.items()}
                if "video_url" in quick.metadata:
                    record["metadata"]["video_url"] = external_video(sheet, row, quick.metadata)
                if row in changed:
                    record["edited"] = True
                    record["local_values"] = json.loads(changed[row]["changes"])
                    if row not in applied:
                        record["findings"].append("Source row changed since editing. Review original values and reset or save again.")
                        record["conflict"] = True
            annotate(snapshot, quick, store(), project_id)
            for record in snapshot["included"]:
                row = record["row"]
                record["source_hash"] = record_hash([sheet["rows"][row - 1], changed.get(row)])
            snapshot["override_conflicts"] = len(set(changed) - applied.keys())

        encoded = json.dumps(snapshot)
        if len(encoded) > 20_000_000:
            raise ValueError("Plan exceeds 20 MB. Select fewer records.")
        with store().transaction() as db:
            if quick:
                db.execute("UPDATE worksheet_settings SET mapping=? WHERE source_id=? AND sheet=?",
                           (quick.model_dump_json(), quick.source_id, quick.sheet))
            db.execute("DELETE FROM execution_plans WHERE approved_at IS NULL AND rowid NOT IN "
                       "(SELECT rowid FROM execution_plans WHERE approved_at IS NULL ORDER BY rowid DESC LIMIT 19)")
            db.execute("INSERT INTO execution_plans(id,project_id,snapshot) VALUES (?,?,?)",
                       (snapshot["id"], project_id, encoded))
        return snapshot

    @app.get("/api/workspace/{project_id}/quick/preset")
    def quick_preset(project_id: int):
        project = store().project(project_id)
        entries = store().rows("""SELECT snapshot FROM execution_plans WHERE project_id=?
                                  AND json_type(snapshot,'$.quick')='object' ORDER BY approved_at IS NOT NULL DESC, rowid DESC LIMIT 1""", (project_id,))
        if entries:
            saved = json.loads(entries[0]["snapshot"])
            try:
                with store().transaction() as db:
                    check_project(db, project, store().settings(), saved, live=app.state.manager.live)
            except ValueError:
                return None
            return saved["quick"]
        return None

    @app.get("/api/workspace/{project_id}/quick/source/{source_id}")
    def quick_source(project_id: int, source_id: int):
        rows = store().rows("SELECT sheets FROM data_sources WHERE project_id=? AND id=?", (project_id, source_id))
        if not rows:
            raise ValueError("Select a source in this project.")
        profiles = [profile(sheet) for sheet in json.loads(rows[0]["sheets"])]
        recommended = next((index for index, sheet in enumerate(profiles) if sheet["fbe"]), 0)
        with store().transaction() as db:
            others = matching_projects(db, source_id, project_id)
            for index, mapping in db.execute("SELECT sheet,mapping FROM worksheet_settings WHERE source_id=? AND mapping IS NOT NULL", (source_id,)):
                if 0 <= index < len(profiles):
                    profiles[index]["mapping"] = json.loads(mapping)
        return {"worksheets": profiles, "recommended": recommended, "other_projects": others}

    @app.post("/api/workspace/{project_id}/quick/preview")
    def quick_preview(project_id: int, data: QuickConfig, paged: bool = False):
        _, sheet = dataset(project_id, data.source_id, data.sheet)
        info = profile(sheet)
        data.metadata = {**info["metadata"], **data.metadata}
        snapshot = prepare_plan(project_id, data.workflow(info), quick=data)
        if paged:
            summary = {key: value for key, value in snapshot.items() if key not in {"included", "invalid", "skipped"}}
            summary["sequences_by_row"] = {r["row"]: r["inputs"]["sequence"] for r in snapshot["included"]}
            return summary
        return snapshot

    def get_quick_plan(db, project_id, plan_id):
        plan = db.execute("SELECT * FROM execution_plans WHERE project_id=? AND id=?",
                          (project_id, plan_id)).fetchone()
        if not plan:
            raise ValueError("Preview these records again.")
        snapshot = json.loads(plan["snapshot"])
        if "quick" not in snapshot:
            raise ValueError("Preview these records in Quick Start.")
        return plan, snapshot

    def check_revision(db, project_id, snapshot):
        quick = snapshot["quick"]
        _, sheet, _, revision = worksheet_revision(db, project_id, quick["source_id"], quick["sheet"])
        if revision != snapshot.get("revision"):
            raise ValueError("Worksheet data or local edits changed. Refresh the record preview.")
        return sheet

    @app.get("/api/workspace/{project_id}/quick/{plan_id}/records")
    def quick_records(project_id: int, plan_id: str, page: int = 1, size: int = 25, search: str = "",
                      status: str = "", eligible_only: bool = False, sort: str = "row"):
        if size not in {10, 25, 50, 100} or page < 1 or len(search) > 200:
            raise ValueError("Choose a valid page, page size, or search.")
        with store().transaction() as db:
            _, snapshot = get_quick_plan(db, project_id, plan_id)
            check_revision(db, project_id, snapshot)
        return record_page(snapshot, search, status, page, size, eligible_only, sort)

    @app.put("/api/workspace/{project_id}/quick/records/{row}")
    def edit_record(project_id: int, row: int, data: RecordEdit):
        if any(len(value) > 64_000 for value in data.values.values()):
            raise ValueError("Local values must be at most 64,000 characters.")
        with store().transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            plan, snapshot = get_quick_plan(db, project_id, data.plan_id)
            sheet = check_revision(db, project_id, snapshot)
            record = next((record for record in snapshot["included"] + snapshot["invalid"]
                           if record["row"] == row), None)
            if plan["approved_at"] or record is None:
                raise ValueError("Select an unregistered record from a current preview to edit it.")
            quick = snapshot["quick"]
            sequences = [int(value) for value in (record["inputs"].get("sequence", ""),
                         record["values"].get("sequence", "").strip().removesuffix(".0"))
                         if value.isascii() and value.isdecimal() and len(value) <= 9]
            registered = any(db.execute("SELECT id FROM jobs WHERE project_id=? AND sequence_key=?",
                                        (project_id, sequence)).fetchone() for sequence in sequences)
            notebooks, known_rows = queue_index(db, project_id, snapshot)
            if registered or row in known_rows or notebook_identity(record["inputs"].get("notebook_url")) in notebooks:
                raise ValueError("This record now has a registered job. Refresh the records to review it.")
            key = (quick["source_id"], quick["sheet"], row)
            values = record.get("local_values", {}) | data.values if data.values else {}
            changes = {field: value for field, value in values.items() if value != record["values"].get(field, "")}
            if changes:
                db.execute("""INSERT INTO record_overrides VALUES (?,?,?,?,?)
                    ON CONFLICT(source_id,sheet,physical_row) DO UPDATE
                    SET original_hash=excluded.original_hash,changes=excluded.changes""",
                           (*key, record_hash(sheet["rows"][row - 1]), json.dumps(changes)))
            else:
                db.execute("DELETE FROM record_overrides WHERE source_id=? AND sheet=? AND physical_row=?", key)
        return {"row": row, "edited": bool(changes)}

    @app.post("/api/workspace/{project_id}/quick/source/{source_id}/{index}/refresh")
    def quick_refresh_source(project_id: int, source_id: int, index: int):
        app.state.google.require_live()
        _, old = dataset(project_id, source_id, index)
        entries = store().rows("SELECT link FROM data_sources WHERE project_id=? AND id=? AND kind='Google Sheets'",
                               (project_id, source_id))
        if not entries or old.get("gid") is None:
            raise ValueError("Choose an imported Google worksheet to refresh.")
        url = entries[0]["link"]
        if old.get("public"):
            name, sheets = public_sheet(url, [old["gid"]])
        else:
            name, sheets = fetch_worksheets(url, [old["gid"]], app.state.google)
        current, = sheets
        changed = [row for row, (before, after) in enumerate(zip_longest(old["rows"], current["rows"]), 1)
                   if before != after]
        register_google(store(), project_id, url, name, sheets)
        return {"changed": len(changed), "rows": changed[:100]}

    @app.post("/api/workspace/{project_id}/quick/{plan_id}/start")
    async def quick_start(project_id: int, plan_id: str, data: QuickStart):
        return start_selection(project_id, plan_id, data, multiple=False)

    @app.post("/api/workspace/{project_id}/quick/{plan_id}/run")
    async def quick_run(project_id: int, plan_id: str, data: RecordSelection):
        return start_selection(project_id, plan_id, data, multiple=True)

    @app.post("/api/workspace/{project_id}/quick/{plan_id}/readiness")
    def readiness(project_id: int, plan_id: str, data: RecordSelection):
        return start_selection(project_id, plan_id, data, multiple=True, review=True)

    def start_selection(project_id, plan_id, data, *, multiple, review=False):
        manager = app.state.manager
        if manager.live and not review and not data.live_approval:
            raise HTTPException(403, "Explicit approval is required for these live rows.")
        profile = app.state.notebook.selected()
        with store().transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            plan, snapshot = get_quick_plan(db, project_id, plan_id)
            if manager.live and (workspace.get() or snapshot.get("browser_mode") == "companion"):
                current, _ = app.state.require_workspace(workspace.get(), snapshot)
                profile = current["notebook_profile"]
            if manager.live and (snapshot.get("notebook_profile") != profile or
                                 (profile != DEFAULT_NOTEBOOK_PROFILE and data.notebook_profile != profile) or
                                 (data.notebook_profile is not None and data.notebook_profile != profile)):
                raise ValueError("The Notebook profile changed. Preview and approve the selected rows again.")
            if snapshot.get("missing_sequences"):
                raise ValueError("Resolve the missing sequence numbers before starting.")
            if review and plan["approved_at"]:
                raise ValueError("Already approved. Open Jobs to resume this plan.")
            if plan["approved_at"]:
                result = json.loads(plan["result"])
                if result["rows"] != data.rows:
                    raise ValueError("Preview again to change the approved row selection.")
                if "batch_id" in result:
                    return result
            else:
                check_revision(db, project_id, snapshot)
                groups = partition_rows(snapshot, data.rows)
                if snapshot["quick"]["operation"] == "queue_video":
                    linked = linked_sequences(db, project_id, snapshot["worksheet"])
                    if any(int(r["inputs"]["sequence"]) in linked for group in groups for r in group):
                        raise ValueError("External video linked. Refresh the worksheet before generation.")
                settings = store().settings()
                check_project(db, store().project(project_id), settings, snapshot, live=manager.live)
                if manager.live:
                    if data.notebook_profile != profile:
                        raise ValueError("Explicitly approve the selected Notebook profile.")
                    if not workspace.get():
                        check_binding(snapshot, settings, preview=True)
                    if matching_projects(db, snapshot["config"]["source_id"], project_id) != snapshot["other_projects"]:
                        raise ValueError("Spreadsheet ownership changed. Preview again.")
                    if snapshot.get("other_projects") and not data.confirm_source:
                        raise ValueError("This spreadsheet is also saved in another project. Confirm the intended project.")
                    if snapshot["quick"]["operation"] == "queue_video":
                        from availability import require_generation
                        require_generation(db, snapshot["verified_account"])
                    snapshot["source_confirmed"] = data.confirm_source
                    snapshot["approved_at"] = datetime.now(UTC).isoformat()
                if not multiple and len(groups) != 1:
                    raise ValueError("Select rows within the configured batch size.")
                if review:
                    manager.ensure_idle()
                    manager.before_start()
                    enqueue(db, project_id, plan_id, dict(snapshot, included=[r for group in groups for r in group]),
                            job_ids=[], review=True)
                    return {"ready": True}
                batches = []
                base = {**snapshot, "invalid": [], "skipped": []}
                registered = queue_index(db, project_id, snapshot)
                for index, records in enumerate(groups):
                    group_id = plan_id if not index else uuid4().hex
                    group = {**base, "id": group_id, "included": records, "quick_group": index + 1}
                    group["selected_record_ids"] = [r["uid"] for r in records]
                    if not all(group["selected_record_ids"]):
                        raise ValueError("Missing production record identity. Refresh and preview again.")
                    if index:
                        db.execute("""INSERT INTO execution_plans(id,project_id,snapshot,approved_at)
                                      VALUES (?,?,?,CURRENT_TIMESTAMP)""",
                                   (group_id, project_id, json.dumps(group)))
                    else:
                        snapshot = group
                    job_ids = []
                    enqueue(db, project_id, group_id, group, job_ids=job_ids, index=registered)
                    batches.append(job_ids)
                result = dict(inserted=len(data.rows), duplicates=0, rows=data.rows, job_ids=batches[0],
                              groups=batches)
                db.execute("""UPDATE execution_plans SET snapshot=?,approved_at=CURRENT_TIMESTAMP,result=? WHERE id=?""",
                           (json.dumps(snapshot), json.dumps(result), plan_id))
            prepared = manager.prepare_start(db, project_id, result["job_ids"], expected_profile=profile)
            result["batch_id"] = prepared[0]
            db.execute("UPDATE execution_plans SET result=? WHERE id=?", (json.dumps(result), plan_id))
        manager.launch(*prepared)
        return result

    @app.post("/api/workspace/{project_id}/plan/{plan_id}/approve")
    def approve(project_id: int, plan_id: str, confirm_source: bool = False):
        with store().transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            plan = db.execute("SELECT * FROM execution_plans WHERE project_id=? AND id=?", (project_id, plan_id)).fetchone()
            if not plan:
                raise ValueError("Preview the workflow again.")
            if plan["approved_at"]:
                return json.loads(plan["result"])
            snapshot = json.loads(plan["snapshot"])
            if "quick" in snapshot:
                raise ValueError("Select valid rows and start from Quick Start.")
            if any(action.startswith("queue_") for action in snapshot["actions"]) and (
                    snapshot["invalid"] or not snapshot["included"]):
                raise ValueError("Resolve invalid inputs and include at least one record.")
            if app.state.manager.live and any(a.startswith("queue_") for a in snapshot["actions"]):
                if workspace.get() or snapshot.get("browser_mode") == "companion":
                    raise HTTPException(403, READ_ONLY)
                settings = store().settings()
                check_project(db, store().project(project_id), settings, snapshot, live=True)
                check_binding(snapshot, settings, preview=True)
                if matching_projects(db, snapshot["config"]["source_id"], project_id) != snapshot["other_projects"]:
                    raise ValueError("Spreadsheet ownership changed. Preview again.")
                if snapshot.get("other_projects") and not confirm_source:
                    raise ValueError("Review and confirm this shared source before queueing.")
                snapshot["source_confirmed"] = confirm_source
                snapshot["approved_at"] = datetime.now(UTC).isoformat()
                snapshot["selected_record_ids"] = [r["uid"] for r in snapshot["included"]]
                if not all(snapshot["selected_record_ids"]):
                    raise ValueError("Missing production identity. Preview again.")
                db.execute("UPDATE execution_plans SET snapshot=? WHERE id=?", (json.dumps(snapshot), plan_id))
            result = enqueue(db, project_id, plan_id, snapshot)
            db.execute("UPDATE execution_plans SET approved_at=CURRENT_TIMESTAMP,result=? WHERE id=?",
                       (json.dumps(result), plan_id))
            return result

    @app.get("/api/workspace/{project_id}/plan/{plan_id}/report")
    def report(project_id: int, plan_id: str):
        plans = store().rows("SELECT snapshot FROM execution_plans WHERE project_id=? AND id=? AND approved_at IS NOT NULL",
                             (project_id, plan_id))
        if not plans:
            raise ValueError("Approve the preview before exporting.")
        return Response(plans[0]["snapshot"], media_type="application/json",
                        headers={"Content-Disposition": 'attachment; filename="contentflow-plan.json"'})
