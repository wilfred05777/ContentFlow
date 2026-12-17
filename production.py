"""Project production ledger derived from saved worksheets and immutable job inputs."""
import csv
import io
import json
import re
from collections import defaultdict
from pathlib import PureWindowsPath

from job_store import DEFAULT_NOTEBOOK_PROFILE, index_sheet
from quick_video import QuickConfig, external_video, linked_sequences, profile, record_hash, status_tags
from workflows import execution_preview


def reconcile(db, source, index, old, sheet, url):
    # Exact matches follow moves. In-place corrections retain their identity.
    positions = defaultdict(list)
    for n, row in enumerate(sheet["rows"], 1):
        positions[record_hash(row)].append(n)
    moves = {}
    for n, row in enumerate(old["rows"], 1):
        matches = positions[record_hash(row)]
        if n in matches:
            moves[n] = n
        elif len(matches) == 1:
            moves[n] = matches[0]
    occupied = set(moves.values())
    if len(occupied) != len(moves):
        raise ValueError("Ambiguous duplicate rows. Review the source before refreshing.")
    for n in range(1, len(old["rows"]) + 1):
        if n not in moves and n <= len(sheet["rows"]) and n not in occupied:
            moves[n] = n
    for table in ("record_overrides", "production_records"):
        db.execute(f"UPDATE {table} SET physical_row=-physical_row WHERE source_id=? AND sheet=?",
                   (source, index))
        db.executemany(f"UPDATE {table} SET physical_row=? WHERE source_id=? AND sheet=? AND physical_row=?",
                       ((new, source, index, -before) for before, new in moves.items()))
    if db.execute("SELECT 1 FROM record_overrides WHERE source_id=? AND sheet=? AND physical_row<0",
                  (source, index)).fetchone():
        raise ValueError("Refresh would orphan a local edit. Review or reset the affected edits first.")
    db.execute("UPDATE production_records SET physical_row=NULL WHERE source_id=? AND sheet=? AND physical_row<0",
               (source, index))
    index_sheet(db, source, index, sheet, url)


def job_has_external_video(db, job_id):
    row = db.execute("""
        SELECT r.physical_row, json_extract(s.sheets, '$[' || r.sheet || ']') AS worksheet, w.mapping
        FROM production_records r JOIN data_sources s ON s.id=r.source_id
        LEFT JOIN worksheet_settings w ON w.source_id=r.source_id AND w.sheet=r.sheet
        WHERE r.job_id=? AND r.physical_row IS NOT NULL""", (job_id,)).fetchone()
    if not row or not row["worksheet"]:
        return False
    sheet = json.loads(row["worksheet"])
    mapping = json.loads(row["mapping"] or "{}")
    metadata = {**profile(sheet)["metadata"], **mapping.get("metadata", {})}
    return bool(external_video(sheet, row["physical_row"], metadata))


def job_details(store, project):
    labels = {DEFAULT_NOTEBOOK_PROFILE: "Original Notebook profile"} | store.settings().get("notebook_profiles", {})
    result = {}
    for j in store.rows("""SELECT j.*, r.uid,r.source_id,r.sheet,r.physical_row,
        COALESCE(p.detail,json_extract(e.snapshot,'$.notebook_profile'),'contentflow') profile,
        json_extract(e.snapshot,'$.verified_account') observed_email, json_extract(w.record,'$.filename') expected
        FROM jobs j LEFT JOIN production_records r ON r.job_id=j.id
        LEFT JOIN events p ON p.batch_id=j.batch_id AND p.status='notebook_profile'
        LEFT JOIN workflow_jobs w ON w.job_id=j.id LEFT JOIN execution_plans e ON e.id=w.plan_id
        WHERE j.project_id=?""", (project,)):
        j["account"] = labels.get(j["profile"], j["profile"])
        if j["profile"].startswith("workspace-") and j["observed_email"]:
            j["account"] = j["observed_email"]
        j["actual"] = PureWindowsPath(j["output_path"]).name if j["output_path"] and j["downloaded_at"] else ""
        j["expected"] = j["expected"] or j["actual"]
        result[j["id"]] = j
    return result


def mapped_rows(db, project, source, index, sheet):
    edits = db.execute("SELECT * FROM record_overrides WHERE source_id=? AND sheet=?",
                       (source, index)).fetchall()
    settings = db.execute("SELECT * FROM worksheet_settings WHERE source_id=? AND sheet=?", (source, index)).fetchone()
    meta = profile(sheet)
    start = meta["start"]
    applied = {e["physical_row"]: json.loads(e["changes"]) for e in edits
               if e["physical_row"] <= len(sheet["rows"]) and
               record_hash(sheet["rows"][e["physical_row"]-1]) == e["original_hash"]}
    conflicts = {e["physical_row"] for e in edits} - applied.keys()
    try:
        if settings and settings["mapping"]:
            cfg = QuickConfig.model_validate_json(settings["mapping"])
        else:
            columns = {k: v for k, v in meta["suggested"].items() if k != "title"}
            cfg = QuickConfig(source_id=source, sheet=index, operation="queue_video", columns=columns)
        cfg.row_target = "*"
        workflow = cfg.workflow(meta)
        start = workflow.start
        plan = execution_preview(workflow, sheet, project, overrides=applied)
        for group in ("included", "invalid"):
            for item in plan[group]:
                n = item["row"]
                inputs = item["inputs"]
                inputs["external_video"] = external_video(sheet, n, {**meta["metadata"], **cfg.metadata})
                yield n, inputs, ("invalid" if n in conflicts else
                                         "eligible" if group == "included" else "invalid")
    except ValueError:
        for n, values in enumerate(sheet["rows"], 1):
            if n >= start and any(x not in ("", None) for x in values):
                yield n, {"external_video": external_video(sheet, n, meta["metadata"])}, "unmapped"


def ledger(store, project_id):
    project = store.project(project_id)
    jobs = job_details(store, project_id)
    sequences = {j["sequence_key"]: j for j in jobs.values()}
    from notebook_workflow import notebook_identity
    notebooks = {notebook_identity(r["notebook_url"]) for r in
                 store.rows("SELECT notebook_url FROM jobs WHERE notebook_url IS NOT NULL")}
    seen = set()
    with store.transaction() as db:
        for src in db.execute("SELECT * FROM data_sources WHERE project_id=?", (project_id,)):
            for i, sheet in enumerate(json.loads(src["sheets"])):
                name = f'{src["name"]} / {sheet["name"]}'
                linked = linked_sequences(db, project_id, sheet["name"])
                links = {r["physical_row"]: r for r in db.execute(
                    "SELECT * FROM production_records WHERE source_id=? AND sheet=?", (src["id"], i))}
                for n, data, kind in mapped_rows(db, project, src["id"], i, sheet):
                    link = links.get(n)
                    job = jobs.get(link["job_id"]) if link else None
                    seq = data.get("sequence", "")
                    if not job and re.fullmatch("[0-9]{1,9}", seq):
                        existing = sequences.get(int(seq))
                        if existing and not existing["uid"] and existing["id"] not in seen:
                            job = existing
                        elif existing:
                            kind = "invalid"
                    identity = notebook_identity(data.get("notebook_url"))
                    if identity and identity in notebooks and not job:
                        kind = "invalid"
                    if identity and kind == "eligible":
                        notebooks.add(identity)
                    video = data.get("external_video")
                    manual = bool(re.fullmatch("[0-9]{1,9}", seq) and int(seq) in linked)
                    if video or manual:
                        kind = "external"
                    if job:
                        seen.add(job["id"])
                        yield dict(job, worksheet=name, uid=job["uid"] or (link["uid"] if link else None), physical_row=n, external_video=video, manual_completion=manual,
                                   tags=sorted(status_tags(job) | ({"external"} if video or manual else set())),
                                   blog_keyword=job["blog_keyword"] or data.get("label", ""),
                                   blog_url=job["blog_url"] or data.get("source_url", ""),
                                   prompt=job["prompt"] or data.get("prompt", ""))
                    else:
                        yield dict(worksheet=name, uid=link["uid"] if link else None, physical_row=n,
                                   sequence=seq, blog_keyword=data.get("label"), blog_url=data.get("source_url"),
                                   prompt=data.get("prompt"), notebook_url=data.get("notebook_url"),
                                   external_video=video, manual_completion=manual, status="ready" if kind == "eligible" else kind,
                                   tags=["external"] if video or manual else sorted(status_tags(None, kind)))
    for key, job in jobs.items():
        if key not in seen:
            yield dict(job, worksheet="Historical jobs", tags=sorted(status_tags(job)))


def activity(store, day):
    labels = {DEFAULT_NOTEBOOK_PROFILE: "Original Notebook profile"} | store.settings().get("notebook_profiles", {})
    labels.update({r["profile"]: r["email"] for r in store.rows("""
        SELECT DISTINCT json_extract(snapshot,'$.notebook_profile') profile,
        json_extract(snapshot,'$.verified_account') email FROM execution_plans
        WHERE approved_at IS NOT NULL AND json_extract(snapshot,'$.browser_mode')='companion'""")})
    stats = {k: dict(account=v, created=0, submitted=0, artifacts=0, downloads=0, failed=0, active=0,
                     restrictions=0, connected="", executed="") for k, v in labels.items()}
    for check in store.rows("SELECT * FROM profile_checks ORDER BY checked_at"):
        if day and check["checked_at"][:10] != day:
            continue
        stat = stats[check["profile"]]
        if check["state"] in ("ready", "homepage", "capacity", "quota"):
            stat["connected"] = check["checked_at"]
        if check["state"] in ("capacity", "quota", "blocked"):
            stat["restrictions"] += 1
    seen = set()
    for event in store.rows("""SELECT e.*,COALESCE(p.detail,'contentflow') profile FROM events e
        LEFT JOIN events p ON p.batch_id=e.batch_id AND p.status='notebook_profile'
        WHERE e.job_id IS NOT NULL ORDER BY e.id"""):
        stat = stats.get(event["profile"])
        if not stat:
            continue
        status = event["status"]
        metric = {"notebook_created":"created", "generation_confirmed":"submitted",
                  "video_ready":"artifacts", "completed":"downloads", "failed":"failed"}.get(status)
        key = event["job_id"], metric
        first = key not in seen
        seen.add(key)
        if day and event["created_at"][:10] != day:
            continue
        stat["executed"] = event["created_at"]
        if metric and first:
            stat[metric] += 1
        if status == "blocked" and re.search("quota|capacity|maximum number|limit reached", event["detail"] or "", re.I):
            stat["restrictions"] += 1
    for project in store.projects():
        for job in job_details(store, project["id"]).values():
            if "running" in status_tags(job) and job["profile"] in stats:
                stats[job["profile"]]["active"] += 1
    return list(stats.values())


def production_csv(rows):
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(["Sequence","Topic","Source URL","Generation prompt","Notebook URL","Account profile",
                     "Job status","Download status","Actual filename","Local file location","File size",
                     "Completion date","Error message","Worksheet","Physical row","Record ID"])
    keys = "sequence blog_keyword blog_url prompt notebook_url account status download_status actual output_path file_size downloaded_at error worksheet physical_row uid".split()
    for row in rows:
        writer.writerow([row.get(k) for k in keys])
    return out.getvalue().encode("utf-8-sig")

