import json
import sqlite3
from uuid import uuid4
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from config import FBE_OUTPUT_DIR, FBE_PREFIX, OUTPUT_DIR
from output_paths import checked_output_file, fbe_video_path, project_output
from spreadsheet_reader import DEFAULT_COLUMNS, FBE_SHEET


def integrity_detail(error):
    return {
        "UNIQUE constraint failed: projects.prefix": "This project prefix is already in use. Choose a different prefix.",
        "UNIQUE constraint failed: jobs.project_id, jobs.sequence_key": "This sequence is already registered for this project. Refresh records and review the job.",
        "UNIQUE constraint failed: jobs.notebook_url": "This notebook is already associated with another job.",
        "UNIQUE constraint failed: jobs.output_path": "This output filename is already registered for another job.",
    }.get(str(error))

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL, prefix TEXT NOT NULL UNIQUE,
 spreadsheet TEXT NOT NULL, worksheet TEXT NOT NULL, columns TEXT NOT NULL, output_dir TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS batches (
 id INTEGER PRIMARY KEY, status TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS jobs (
 id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id),
 record_id TEXT NOT NULL, sequence TEXT NOT NULL, sequence_key INTEGER NOT NULL,
 blog_keyword TEXT NOT NULL, blog_url TEXT NOT NULL, prompt TEXT NOT NULL,
 notebook_url TEXT, video_title TEXT, video_status TEXT, download_status TEXT,
 status TEXT NOT NULL DEFAULT 'pending', checkpoint TEXT NOT NULL DEFAULT 'pending',
 batch_id INTEGER REFERENCES batches(id), output_path TEXT, file_size INTEGER,
 downloaded_at TEXT, attempts INTEGER NOT NULL DEFAULT 0, error TEXT,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(project_id, sequence_key), UNIQUE(notebook_url), UNIQUE(output_path)
);
CREATE TABLE IF NOT EXISTS events (
 id INTEGER PRIMARY KEY, job_id INTEGER REFERENCES jobs(id), batch_id INTEGER REFERENCES batches(id),
 status TEXT NOT NULL, detail TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""
WORKSPACE_SCHEMA = """
CREATE TABLE IF NOT EXISTS data_sources(
 id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id),
 name TEXT NOT NULL, kind TEXT NOT NULL, fingerprint TEXT NOT NULL, sheets TEXT NOT NULL,
 original BLOB, link TEXT, UNIQUE(project_id, fingerprint)
);
CREATE TABLE IF NOT EXISTS workflow_versions(
 id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id),
 workflow TEXT NOT NULL, version INTEGER NOT NULL, config TEXT NOT NULL,
 UNIQUE(project_id, workflow, version)
);
CREATE TABLE IF NOT EXISTS execution_plans(
 id TEXT PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id),
 snapshot TEXT NOT NULL, result TEXT, approved_at TEXT
);
CREATE TABLE IF NOT EXISTS workflow_jobs(
 job_id INTEGER PRIMARY KEY REFERENCES jobs(id), plan_id TEXT NOT NULL REFERENCES execution_plans(id),
 action TEXT NOT NULL, record TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS record_overrides(
 source_id INTEGER NOT NULL REFERENCES data_sources(id),
 sheet INTEGER NOT NULL, physical_row INTEGER NOT NULL,
 original_hash TEXT NOT NULL, changes TEXT NOT NULL,
 PRIMARY KEY(source_id,sheet,physical_row)
);
"""

GOOGLE_SCHEMA = """
CREATE TABLE IF NOT EXISTS google_sources(
 project_id INTEGER NOT NULL REFERENCES projects(id),
 spreadsheet_id TEXT NOT NULL,
 source_id INTEGER NOT NULL UNIQUE REFERENCES data_sources(id),
 refreshed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(project_id, spreadsheet_id)
);
CREATE TABLE IF NOT EXISTS project_defaults(
 project_id INTEGER PRIMARY KEY REFERENCES projects(id),
 workflow TEXT NOT NULL DEFAULT '',
 batch_size INTEGER CHECK(batch_size IN (1,3,5,10))
);
"""

PRODUCTION_SCHEMA = """
CREATE TABLE IF NOT EXISTS production_records(
 uid TEXT PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES data_sources(id),
 sheet INTEGER NOT NULL, physical_row INTEGER, job_id INTEGER UNIQUE REFERENCES jobs(id),
 UNIQUE(source_id,sheet,physical_row)
);
CREATE TABLE IF NOT EXISTS worksheet_settings(
 source_id INTEGER NOT NULL REFERENCES data_sources(id), sheet INTEGER NOT NULL,
 imported_at TEXT, refreshed_at TEXT, original_url TEXT, mapping TEXT,
 PRIMARY KEY(source_id,sheet)
);
CREATE TABLE IF NOT EXISTS profile_checks(
 profile TEXT NOT NULL, state TEXT NOT NULL, checked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def index_sheet(db, source, index, sheet, url=None, *, legacy=False):
    stamp = None if legacy else datetime.now(UTC).isoformat()
    db.execute("""INSERT INTO worksheet_settings VALUES (?,?,?,?,?,NULL)
                  ON CONFLICT(source_id,sheet) DO UPDATE SET refreshed_at=excluded.refreshed_at""",
               (source, index, stamp, stamp if url else None, url))
    db.executemany("INSERT OR IGNORE INTO production_records VALUES (?,?,?,?,NULL)",
                   ((uuid4().hex, source, index, n) for n in range(1, len(sheet["rows"]) + 1)))


def migrate_production(db, path, existing):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='production_records'").fetchone():
        return
    if existing:
        backup = path.with_suffix(".pre-v033.db")
        if backup.exists():
            backup = path.with_suffix(f".pre-v033-{uuid4().hex}.db")
        with closing(sqlite3.connect(backup)) as copy:
            db.backup(copy)
            if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Database backup failed verification.")
    db.executescript("BEGIN IMMEDIATE;"+SCHEMA+WORKSPACE_SCHEMA+GOOGLE_SCHEMA+PRODUCTION_SCHEMA)
    for src in db.execute("SELECT id,sheets,link FROM data_sources"):
        for idx, sheet in enumerate(json.loads(src["sheets"])):
            index_sheet(db, src["id"], idx, sheet, src["link"], legacy=True)
    for plan in db.execute("SELECT snapshot FROM execution_plans ORDER BY rowid"):
        config = json.loads(plan[0]).get("quick")
        if config:
            db.execute("UPDATE worksheet_settings SET mapping=? WHERE source_id=? AND sheet=?",
                       (json.dumps(config), config["source_id"], config["sheet"]))
    for job in db.execute("""SELECT j.id,j.record_id,e.snapshot FROM jobs j JOIN workflow_jobs w
                             ON j.id=w.job_id JOIN execution_plans e ON e.id=w.plan_id"""):
        config = json.loads(job["snapshot"])["config"]
        db.execute("UPDATE production_records SET job_id=? WHERE source_id=? AND sheet=? AND physical_row=?",
                   (job["id"], config["source_id"], config["sheet"], job["record_id"]))
    db.commit()


DEFAULT_SETTINGS = dict(batch_size=10, concurrency=10, pacing_seconds=2.0, sign_in_seconds=180,
                        navigation_ms=30000, generation_seconds=1800, output_dir=OUTPUT_DIR.as_posix(),
                        log_level="INFO", browser_channel="chrome", video_format="Short")
RETRYABLE = {"pending", "blocked", "failed", "cancelled"}
DEFAULT_NOTEBOOK_PROFILE = "contentflow"


class JobStore:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        existing = path.exists() and path.stat().st_size > 0
        with self.transaction() as db:
            migrate_production(db, path, existing)
            db.executescript(SCHEMA + WORKSPACE_SCHEMA + GOOGLE_SCHEMA)
            db.execute("INSERT OR IGNORE INTO projects VALUES (1,?,?,?,?,?,?)",
                       ("Funnel Builders Expert", FBE_PREFIX, FBE_SHEET, "Reels FBE",
                        json.dumps(DEFAULT_COLUMNS), FBE_OUTPUT_DIR.as_posix()))
            db.execute("INSERT OR IGNORE INTO settings VALUES (1,?)", (json.dumps(DEFAULT_SETTINGS),))

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            yield db

    def rows(self, query, parameters=()):
        with self.transaction() as db:
            return [dict(row) for row in db.execute(query, parameters)]

    def projects(self):
        rows = self.rows("""SELECT p.*, COALESCE(d.workflow,'') default_workflow, d.batch_size default_batch_size
                            FROM projects p LEFT JOIN project_defaults d ON d.project_id=p.id ORDER BY p.id""")
        return [{**row, "columns": json.loads(row["columns"])} for row in rows]

    def project(self, project_id):
        for project in self.projects():
            if project["id"] == project_id:
                return project
        raise ValueError("Project does not exist.")

    def save_project(self, project_id, project):
        fields = ("name", "prefix", "spreadsheet", "worksheet", "columns", "output_dir")
        values = [json.dumps(project[field]) if field == "columns" else project[field] for field in fields]
        with self.transaction() as db:
            if project_id is None:
                project_id = db.execute("INSERT INTO projects(name,prefix,spreadsheet,worksheet,columns,output_dir) VALUES (?,?,?,?,?,?)",
                                        values).lastrowid
            existing = db.execute("SELECT prefix FROM projects WHERE id=?", (project_id,)).fetchone()
            if not existing:
                raise ValueError("Project does not exist.")
            if existing["prefix"] != project["prefix"] and db.execute("SELECT 1 FROM jobs WHERE project_id=?", (project_id,)).fetchone():
                raise ValueError("A project prefix cannot change after jobs are imported.")
            db.execute("UPDATE projects SET name=?,prefix=?,spreadsheet=?,worksheet=?,columns=?,output_dir=? WHERE id=?", (*values, project_id))
            if "default_workflow" in project or "default_batch_size" in project:
                workflow, size = project.get("default_workflow", ""), project.get("default_batch_size")
                if workflow and not db.execute("SELECT 1 FROM workflow_versions WHERE project_id=? AND workflow=?",
                                               (project_id, workflow)).fetchone():
                    raise ValueError("Select a default workflow belonging to this project.")
                db.execute("""INSERT INTO project_defaults(project_id,workflow,batch_size) VALUES (?,?,?)
                              ON CONFLICT(project_id) DO UPDATE SET workflow=excluded.workflow,batch_size=excluded.batch_size""",
                           (project_id, workflow, size))
            return project_id

    def settings(self):
        return DEFAULT_SETTINGS | json.loads(self.rows("SELECT value FROM settings WHERE id=1")[0]["value"])

    def save_settings(self, settings):
        with self.transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            current = json.loads(db.execute("SELECT value FROM settings WHERE id=1").fetchone()[0])
            db.execute("UPDATE settings SET value=? WHERE id=1", (json.dumps(current | settings),))

    def import_records(self, project_id, records):
        inserted = 0
        with self.transaction() as db:
            for record in records:
                cursor = db.execute(
                    """INSERT INTO jobs(project_id,record_id,sequence,sequence_key,blog_keyword,blog_url,prompt)
                       VALUES (?,?,?,?,?,?,?) ON CONFLICT(project_id,sequence_key) DO NOTHING""",
                    (project_id, record["record_id"], record["sequence"], int(record["sequence"]),
                     record["blog_keyword"], record["blog_url"], record["prompt"]),
                )
                inserted += cursor.rowcount
            self._event(db, "imported", detail=f"{inserted} records added; {len(records)-inserted} already present")
        return {"inserted": inserted, "duplicates": len(records) - inserted}

    def jobs(self, project_id):
        return self.rows("SELECT * FROM jobs WHERE project_id=? ORDER BY sequence_key", (project_id,))

    def job(self, job_id):
        return self.rows("SELECT * FROM jobs WHERE id=?", (job_id,))[0]

    def record_reference_download(self, *, sequence, notebook_url, title, path):
        from download_manager import existing_result
        path = checked_output_file(path, live=True)
        if not title or not notebook_url or existing_result(path) != "video_already_present":
            raise ValueError("Reference download requires an identified, validated MP4.")
        with self.transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            project = db.execute("SELECT id FROM projects WHERE prefix=?", (FBE_PREFIX,)).fetchone()
            if project is None:
                raise ValueError("The FBE project is missing from the dashboard database.")
            row = db.execute(
                "SELECT * FROM jobs WHERE project_id=? AND sequence_key=?",
                (project["id"], int(sequence)),
            ).fetchone()
            values = (notebook_url, title, str(path), path.stat().st_size,
                      datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat())
            if row is None:
                job_id = db.execute(
                    """INSERT INTO jobs(project_id,record_id,sequence,sequence_key,blog_keyword,blog_url,prompt,
                       notebook_url,video_title,output_path,file_size,downloaded_at,
                       status,checkpoint,video_status,download_status)
                       VALUES (?,?,?,?,'','','',?,?,?,?,?,'completed','downloaded','ready','validated')""",
                    (project["id"], f"reference:{notebook_url}", sequence, int(sequence), *values),
                ).lastrowid
            else:
                if (row["notebook_url"] != notebook_url or row["output_path"] not in (None, str(path))
                        or row["status"] not in RETRYABLE | {"completed"}):
                    raise ValueError("FBE sequence 01 conflicts with an existing dashboard job.")
                job_id = row["id"]
                if (row["status"], row["download_status"], row["output_path"], row["file_size"]) == (
                        "completed", "validated", str(path), values[3]):
                    return job_id
                db.execute(
                    """UPDATE jobs SET notebook_url=?,video_title=?,output_path=?,file_size=?,downloaded_at=?,
                       status='completed',checkpoint='downloaded',video_status='ready',download_status='validated',
                       error=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                    (*values, job_id),
                )
            self._event(db, "completed", job_id, detail="Existing reference video validated")
            return job_id

    def reference_target(self, sequence, notebook_url, title):
        project = next((project for project in self.projects() if project["prefix"] == FBE_PREFIX), None)
        if project is None:
            raise ValueError("The FBE project is missing from the dashboard database.")
        rows = self.rows("SELECT notebook_url,output_path FROM jobs WHERE project_id=? AND sequence_key=?",
                         (project["id"], int(sequence)))
        if rows:
            row = rows[0]
            if row["notebook_url"] != notebook_url:
                raise ValueError("FBE sequence 01 conflicts with an existing dashboard job.")
            if row["output_path"]:
                return checked_output_file(Path(row["output_path"]), live=True)
        directory = project_output(project, self.settings(), live=True, create=True)
        return fbe_video_path(sequence, title, directory)

    def begin_batch(self, project_id, ids, limit, *, notebook_profile=None):
        with self.transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            return self.register_batch(db, project_id, ids, limit, notebook_profile=notebook_profile)

    def register_batch(self, db, project_id, ids, limit, *, notebook_profile=None):
        if not ids or len(set(ids)) != len(ids) or len(ids) > limit:
            raise ValueError("Select distinct jobs within the configured batch size.")
        if db.execute("SELECT 1 FROM batches WHERE status IN ('running','paused')").fetchone():
            raise ValueError("A batch is already active.")
        eligible = {row["id"]: row for row in db.execute("""
            SELECT j.id,j.status,j.batch_id,j.attempts,e.detail AS profile FROM jobs j
            LEFT JOIN events e ON e.batch_id=j.batch_id AND e.status='notebook_profile'
            WHERE j.project_id=?""", (project_id,)) if row["status"] in RETRYABLE}
        if not set(ids) <= eligible.keys():
            raise ValueError("Only pending, blocked, failed, or cancelled jobs in this project may run.")
        if notebook_profile:
            for job_id in ids:
                job = eligible[job_id]
                if job["batch_id"] is not None or job["attempts"]:
                    if (job["profile"] or DEFAULT_NOTEBOOK_PROFILE) != notebook_profile:
                        raise ValueError("These jobs are assigned to a different Notebook profile. Select their original profile to resume.")
        batch_id = db.execute("INSERT INTO batches(status) VALUES ('running')").lastrowid
        db.executemany("UPDATE jobs SET batch_id=?,status='queued',error=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                       [(batch_id, job_id) for job_id in ids])
        self._event(db, "running", batch=batch_id)
        if notebook_profile:
            self._event(db, "notebook_profile", batch=batch_id, detail=notebook_profile)
        return batch_id

    @staticmethod
    def _event(db, status, job=None, batch=None, detail=None):
        db.execute("INSERT INTO events(job_id,batch_id,status,detail) VALUES (?,?,?,?)",
                   (job, batch, status, detail))

    def transition(self, job_id, status, *, checkpoint=None, error=None, **fields):
        allowed = {"notebook_url", "video_title", "video_status", "download_status", "output_path",
                   "file_size", "downloaded_at", "attempts"}
        if not fields.keys() <= allowed:
            raise ValueError("Unknown job field.")
        fields.update(status=status, error=error)
        if checkpoint is not None:
            fields["checkpoint"] = checkpoint
        with self.transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            if status == "completed":
                from download_manager import existing_result
                job = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
                target = Path(job["output_path"] or "")
                if (job["status"] != "downloaded" or job["download_status"] != "validated"
                        or not job["downloaded_at"] or not job["video_title"] or not job["notebook_url"]
                        or job["video_status"] != "ready" or target.suffix.lower() != ".mp4"
                        or existing_result(target) != "video_already_present"
                        or target.stat().st_size != job["file_size"]
                        or fields.keys() - {"status", "error", "checkpoint"}):
                    raise ValueError("Completion requires a registered, validated video download.")
            assignments = ", ".join(f"{key}=?" for key in fields)
            db.execute(f"UPDATE jobs SET {assignments},updated_at=CURRENT_TIMESTAMP WHERE id=?", (*fields.values(), job_id))
            batch = db.execute("SELECT batch_id FROM jobs WHERE id=?", (job_id,)).fetchone()[0]
            self._event(db, status, job_id, batch, error)
            if status == "generation_submitted" and checkpoint == status:
                self._event(db, "generation_confirmed", job_id, batch)

    def batch_status(self, batch, status):
        with self.transaction() as db:
            db.execute("UPDATE batches SET status=? WHERE id=?", (status, batch))
            self._event(db, status, batch=batch)

    def recover(self):
        with self.transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            for row in db.execute("SELECT id FROM batches WHERE status IN ('running','paused')").fetchall():
                batch = row["id"]
                db.execute("""INSERT INTO events(job_id,batch_id,status,detail)
                              SELECT id,batch_id,'blocked','Interrupted; resume from saved checkpoint.'
                              FROM jobs WHERE batch_id=? AND status NOT IN
                              ('pending','completed','failed','blocked','cancelled')""", (batch,))
                db.execute("""UPDATE jobs SET status='blocked',error='Interrupted; resume from saved checkpoint.',
                              updated_at=CURRENT_TIMESTAMP WHERE batch_id=?
                              AND status NOT IN ('pending','completed','failed','blocked','cancelled')""", (batch,))
                db.execute("UPDATE batches SET status='interrupted' WHERE id=?", (batch,))
                self._event(db, "interrupted", batch=batch)
