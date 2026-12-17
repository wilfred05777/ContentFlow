"""Quick Start adapter for the existing workflow and batch queue."""
import hashlib
import json
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from datasets import cell, letter
from notebook_workflow import notebook_identity, notebook_url
from output_paths import workflow_video_path
from records import format_sequence
from spreadsheet_reader import column_index
from workflows import Workflow, valid_url

LABELS = {"sequence": "Sequence", "source_url": "Blog or source URL", "prompt": "Generation prompt",
          "label": "Topic", "notebook_url": "Existing notebook URL", "title": "Expected artifact title"}
FBE = {"label": "A", "source_url": "B", "sequence": "C", "prompt": "D", "notebook_url": "F"}
HEADERS = {"sequence": r"\b(sequence|seq|number)\b", "source_url": r"\b(url|address)\b|\b(blog|article|source)\b.*\blink\b",
           "prompt": r"\b(prompt|instructions?)\b", "label": r"\b(topic|keyword|subject)\b",
           "notebook_url": r"\b(notebook\w*|gemini)\b", "title": r"\b(artifact|video)\b.*\b(title|name)\b"}


def column_kind(values, role):
    if not values:
        return role in {"label", "notebook_url", "title"}
    def valid(value):
        value = value.strip()
        if role == "sequence":
            return bool(re.fullmatch(r"[0-9]{1,9}(?:\.0+)?", value))
        if role == "source_url":
            return valid_url(value) and not notebook_url(value)
        if role == "notebook_url":
            return valid_url(value) and bool(notebook_url(value))
        if role == "prompt":
            return not valid_url(value) and not value.isdigit()
        return True
    return sum(map(valid, values)) * 2 > len(values)


def profile(sheet):
    width = sheet["width"]
    header, start = sheet["header"], sheet["start"]
    fbe = sheet["name"].strip().casefold() == "reels fbe"
    if fbe and width >= 4:
        for row in range(1, min(10, len(sheet["rows"])) + 1):
            if all(re.search(HEADERS[role], cell(sheet, row, c), re.I)
                   for role, c in (("label", 1), ("source_url", 2), ("prompt", 4))):
                header, start = row, row + 1
                break
    columns = [{"letter": letter(c), "header": cell(sheet, header, c) if header else ""}
               for c in range(1, width + 1)]
    samples = [[value for row in range(start, min(len(sheet["rows"]) + 1, start + 80))
                if (value := cell(sheet, row, c)).strip()] for c in range(1, width + 1)]
    suggested = {}
    for role, pattern in HEADERS.items():
        matching = [column["letter"] for column, values in zip(columns, samples)
                    if re.search(pattern, column["header"], re.I) and column_kind(values, role)
                    and not (role == "source_url" and re.search(r"\bvideo\b", column["header"], re.I)
                             and not re.search(r"\b(blog|article|source)\b", column["header"], re.I))]
        if len(matching) == 1:
            suggested[role] = matching[0]
    if fbe and width >= 3 and not columns[2]["header"].strip() and column_kind(samples[2], "sequence"):
        suggested.setdefault("sequence", "C")
    fbe_ok = fbe and all(suggested.get(role) == FBE[role] for role in ("label", "source_url", "sequence", "prompt"))
    metadata = {}
    for role, pattern in (("video_url", r"(?i)\bvideo\b.*\b(link|url)\b"),
                          ("location", r"(?i)\bvideo location\b")):
        matches = [c["letter"] for c in columns if re.search(pattern, c["header"])
                   and not re.search(HEADERS["notebook_url"], c["header"], re.I)]
        if len(matches) == 1:
            metadata[role] = matches[0]
    if fbe_ok:
        if width >= 5:
            metadata["video_url"] = "E"
        if width >= 6:
            suggested.setdefault("notebook_url", "F")
        if width >= 7:
            metadata["location"] = "G"
    return dict(name=sheet["name"], columns=columns, header=header, start=start, suggested=suggested, metadata=metadata,
                fbe=fbe, fbe_compatible=fbe_ok, rows=len(sheet["rows"]))


def linked_sequences(db, project_id, worksheet):
    """Use saved Google links when an older copy of the same worksheet is previewed."""
    linked = set()
    for source in db.execute("SELECT id,sheets FROM data_sources WHERE project_id=? AND kind='Google Sheets'",
                             (project_id,)):
        for index, sheet in enumerate(json.loads(source["sheets"])):
            if sheet["name"].strip().casefold() != worksheet.strip().casefold():
                continue
            settings = db.execute("SELECT mapping FROM worksheet_settings WHERE source_id=? AND sheet=?",
                                  (source["id"], index)).fetchone()
            mapping = json.loads(settings["mapping"]) if settings and settings["mapping"] else {}
            info = profile(sheet)
            sequence = mapping.get("columns", {}).get("sequence") or info["suggested"].get("sequence")
            metadata = {**info["metadata"], **mapping.get("metadata", {})}
            if not sequence or not metadata.get("video_url"):
                continue
            for row in range(mapping.get("start") or info["start"], len(sheet["rows"]) + 1):
                raw = cell(sheet, row, column_index(sequence) + 1).strip()
                if re.fullmatch(r"[0-9]{1,9}(?:\.0+)?", raw) and external_video(sheet, row, metadata):
                    linked.add(int(raw.split(".")[0]))
    return linked


def external_video(sheet, row, metadata):
    col = metadata.get("video_url")
    if not col:
        return ""
    details = sheet.get("details", {}).get(f"{col.upper()}{row}", {})
    return cell(sheet, row, column_index(col) + 1).strip() or details.get("hyperlink", "")


class QuickConfig(BaseModel):
    source_id: int = Field(gt=0)
    sheet: int = Field(ge=0)
    operation: Literal["queue_video", "queue_download"]
    columns: dict[str, str] = Field(max_length=6)
    generate_later: bool = False
    metadata: dict[Literal["video_url","location","status","metadata"], str] = Field(default_factory=dict)
    row_target: str = Field(default="*", pattern=r"^(\*|[0-9,:\-–— ]+)$", max_length=2000)
    sequences: str = Field(default="", pattern=r"^[0-9, ]*$", max_length=2000)
    sequence_start: int | None = Field(default=None, ge=0, le=99999999)
    header: int | None = Field(default=None, ge=0)
    start: int | None = Field(default=None, ge=1)
    batch_size: Literal[1, 3, 5, 10] = 1
    concurrency: int = Field(default=1, ge=1, le=10)
    output_dir: str = Field(default="", max_length=240)
    filename_template: str = Field(default="", max_length=120)

    def workflow(self, sheet):
        required = {"sequence", "source_url", "prompt"} if self.operation == "queue_video" else {"sequence", "notebook_url"}
        optional = {"label", "notebook_url"} if self.operation == "queue_video" else {"label", "title"}
        columns = {key: value.strip().upper() for key, value in self.columns.items() if value.strip()}
        available = {item["letter"] for item in sheet["columns"]}
        if not set(self.metadata.values()) <= available:
            raise ValueError("Choose metadata columns within the worksheet.")
        if not set(columns) <= required | optional:
            raise ValueError("Select columns for the requested video operation.")
        if self.sequence_start is not None and ("sequence" in columns or self.sequences.strip()):
            raise ValueError("Use a sequence column for sequence filtering, or generated numbering on its own.")
        if len(set(columns.values())) != len(columns):
            raise ValueError("Assign distinct columns to each input.")
        fields = [{"id": key, "name": LABELS[key], "type": "column", "source": value}
                  for key, value in columns.items()]
        if self.sequence_start is not None:
            fields.append({"id": "sequence", "name": "Sequence", "type": "sequence", "source": str(self.sequence_start)})
        bindings = {field["id"]: field["id"] for field in fields}
        if not required <= bindings.keys():
            raise ValueError("Assign every required input column before previewing.")
        return Workflow(name="Quick Start · " + ("Short videos" if self.operation == "queue_video" else "Existing downloads"),
                        source_id=self.source_id, sheet=self.sheet,
                        header=sheet["header"] if self.header is None else self.header,
                        start=sheet["start"] if self.start is None else self.start,
                        target=self.row_target.translate(str.maketrans("–—", "--")), fields=fields, bindings=bindings,
                        actions=[{"action": self.operation}],
                        batch_size=self.batch_size, concurrency=self.concurrency, output_dir=self.output_dir,
                        filename_template=self.filename_template)


class QuickStart(BaseModel):
    rows: list[int] = Field(min_length=1, max_length=10)
    live_approval: bool = False
    confirm_source: bool = False
    notebook_profile: str | None = None


class RecordEdit(BaseModel):
    plan_id: str = Field(max_length=32)
    values: dict[Literal["sequence", "label", "source_url", "prompt", "notebook_url"], str] = Field(max_length=5)


class RecordSelection(QuickStart):
    rows: list[int] = Field(min_length=1, max_length=10_000)


def record_hash(values):
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


def worksheet_revision(db, project_id, source_id, sheet_index):
    source = db.execute("SELECT name,sheets FROM data_sources WHERE id=? AND project_id=?",
                        (source_id, project_id)).fetchone()
    sheets = json.loads(source["sheets"]) if source else []
    if not 0 <= sheet_index < len(sheets):
        raise ValueError("Select a worksheet belonging to this project.")
    sheet = sheets[sheet_index]
    edits = [dict(row) for row in db.execute("""
        SELECT physical_row,original_hash,changes FROM record_overrides
        WHERE source_id=? AND sheet=? ORDER BY physical_row""", (source_id, sheet_index))]
    return source["name"], sheet, edits, record_hash([sheet, edits])


def worksheet_jobs(db, project_id, source_id, sheet):
    jobs = db.execute("""SELECT j.*,r.physical_row FROM production_records r
                         JOIN jobs j ON j.id=r.job_id WHERE j.project_id=? AND r.source_id=?
                         AND r.sheet=? AND r.physical_row IS NOT NULL""", (project_id, source_id, sheet))
    return {job["physical_row"]: dict(job) for job in jobs}


def partition_rows(snapshot, rows):
    records = {record["row"]: record for record in snapshot["included"]}
    if (len(set(rows)) != len(rows) or not set(rows) <= records.keys() or snapshot["missing_sequences"]):
        raise ValueError("Review the selected eligible records and resolve missing sequence numbers.")
    size = snapshot["config"]["batch_size"]
    ordered = sorted(rows)
    return [[records[row] for row in ordered[start:start + size]] for start in range(0, len(ordered), size)]


def status_tags(job, kind=""):
    if not job:
        return {"unprocessed", "ready" if kind == "eligible" else "manual"}
    status = job["status"]
    tags = {status}
    if status not in {"pending", "completed", "failed", "blocked", "cancelled"}:
        tags.add("running")
    if status in {"failed", "blocked"}:
        tags.add("manual")
    if job.get("download_status") == "validated" and job.get("downloaded_at") and job.get("file_size"):
        tags.add("downloaded")
    return tags


def record_page(snapshot, search, status, page, size, eligible_only=False, sort="row"):
    record_groups = {"eligible": snapshot["included"], "invalid": snapshot["invalid"], "registered": snapshot["skipped"]}
    totals = {kind: len(entries) for kind, entries in record_groups.items()}
    for kind in ("blocked", "completed"):
        totals[kind] = sum(record.get("job", {}).get("status") == kind for record in snapshot["skipped"])
    query = search.strip().casefold()
    matches = []
    for kind, records in record_groups.items():
        if eligible_only and kind != "eligible":
            continue
        for record in records:
            tags = status_tags(record.get("job"), kind)
            if record.get("external") and not record.get("job") and kind != "eligible":
                tags.clear()
            if record.get("external"):
                tags.add("external")
            if status and status != kind and status not in tags:
                continue
            if query and not any(query in str(value).casefold() for value in (
                    record["row"], *record["inputs"].values(), *record["findings"])):
                continue
            matches.append({**record, "kind": kind})
    matches.sort(key=lambda entry: entry["row"])
    if sort == "sequence":
        matches.sort(key=lambda r: (len(str(r["inputs"].get("sequence", "")).lstrip("0")), str(r["inputs"].get("sequence", "")).lstrip("0")))
    elif sort == "label":
        matches.sort(key=lambda r: str(r["inputs"].get("label", "")).casefold())
    pages = max(1, (len(matches) + size - 1) // size)
    page = min(page, pages)
    return dict(records=matches[(page - 1) * size:page * size], page=page, pages=pages, total=len(matches),
                totals=totals, eligible_rows=[record["row"] for record in snapshot["included"]])


def annotate(snapshot, config, store, project_id):
    jobs = {job["sequence_key"]: job for job in store.jobs(project_id)}
    notebooks = {identity: job for job in store.rows("SELECT id,project_id,sequence,status,error,notebook_url FROM jobs WHERE notebook_url IS NOT NULL")
                 if (identity := notebook_identity(job["notebook_url"]))}
    with store.transaction() as db:
        linked = linked_sequences(db, project_id, snapshot["worksheet"])
        known_rows = worksheet_jobs(db, project_id, config.source_id, config.sheet)
        identities = {r[0]: r[1] for r in db.execute(
            "SELECT physical_row,uid FROM production_records WHERE source_id=? AND sheet=?",
            (config.source_id, config.sheet))}
    from production import job_details
    details = job_details(store, project_id)
    parts = [part.strip() for part in config.sequences.split(",") if part.strip()]
    if any(len(part) > 9 for part in parts):
        raise ValueError("Target sequence numbers must contain at most nine digits.")
    requested = {int(format_sequence(part)) for part in parts}
    found = set()
    skipped = []
    planned_notebooks = set()
    for group in ("included", "invalid"):
        selected = []
        for record in snapshot[group]:
            record["uid"] = identities.get(record["row"])
            inputs = record["inputs"]
            raw = inputs.get("sequence", "")
            sequence = int(raw) if re.fullmatch(r"[0-9]{1,9}", raw) else None
            if requested and sequence not in requested:
                snapshot["excluded"] += 1
                continue
            found.add(sequence)
            existing = known_rows.get(record["row"]) or jobs.get(sequence)
            notebook = notebook_identity(inputs.get("notebook_url"))
            previous = record["values"].get("sequence", "").strip()
            original_sequence = re.fullmatch(r"([0-9]{1,9})(?:\.0+)?", previous)
            if original_sequence:
                existing = existing or jobs.get(int(original_sequence[1]))
            video_link = record.get("metadata", {}).get("video_url", "").strip()
            if sequence in linked or video_link:
                record["external"] = True
                if config.operation == "queue_video":
                    record["findings"].append("A saved Google worksheet with this name and sequence has an external video. Review the original sheet."
                                              if not video_link else
                                              "External video link found. Review the linked video before further production.")
                if config.operation == "queue_video" and not existing and notebook not in notebooks:
                    skipped.append(record)
                    continue
            if existing or notebook in notebooks:
                owner = existing or notebooks[notebook]
                if owner["project_id"] == project_id:
                    record["job"] = {k: details[owner["id"]][k] for k in (
                        "id", "sequence", "status", "error", "notebook_url", "account", "profile", "expected",
                        "actual", "download_status", "video_status", "downloaded_at", "file_size")}
                    record["filename"] = record["job"]["expected"]
                record["findings"].append("Already downloaded" if owner["status"] == "completed" else
                                          "Existing job registered." if owner["project_id"] == project_id else
                                          "Notebook belongs to another project.")
                skipped.append(record)
                continue
            if group == "included":
                if notebook and notebook in planned_notebooks:
                    record["findings"].append("Notebook is already assigned to another selected record.")
                if notebook:
                    planned_notebooks.add(notebook)
                title = inputs.get("title") or "{title}"
                try:
                    record["filename"] = workflow_video_path(inputs["sequence"], title, snapshot["project_prefix"],
                                                             Path("."), config.filename_template).name
                except ValueError as error:
                    record["findings"].append(str(error))
            selected.append(record)
        snapshot[group] = selected
    bad = [record for record in snapshot["included"] if record["findings"]]
    snapshot["included"] = [record for record in snapshot["included"] if not record["findings"]]
    snapshot["invalid"].extend(bad)
    snapshot.update(quick=config.model_dump(), skipped=skipped, missing_sequences=sorted(requested - found))
    return snapshot
