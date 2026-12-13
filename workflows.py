"""Validated workflow configuration and deterministic execution previews."""
import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, model_validator

from datasets import bounds, cell, letter, selected_cells
from records import TestRecord, format_sequence

ACTIONS = {
    "audit": dict(label="Audit worksheet", inputs=[], outputs=["findings"], permission="local",
                  description="Inspect the selected source and report validation findings.",
                  preconditions=["worksheet"], side_effects=["approved report"], timeout="bounded by worksheet limits",
                  retry="repeat preview"),
    "queue_video": dict(label="Queue Short video jobs", inputs=["source_url", "prompt", "sequence"],
                        outputs=["job_id"], permission="local queue; separate approval to start a live batch",
                        description="Queue Short video jobs using the existing persistent worker.",
                        preconditions=["valid preview", "local approval"], side_effects=["insert pending jobs"],
                        timeout="browser settings at start", retry="reconcile notebook and generation checkpoints"),
    "queue_download": dict(label="Queue existing video downloads", inputs=["notebook_url", "sequence"],
                           outputs=["job_id"], permission="local queue; separate approval for downloads",
                           description="Queue verified existing-artifact downloads.",
                           optional_inputs=["title"], preconditions=["valid preview", "unique completed artifact"],
                           side_effects=["insert pending jobs"], timeout="browser settings at start",
                           retry="check the registered target before another transfer"),
}
OPERATORS = ["equals", "does not equal", "contains", "does not contain", "starts with", "ends with",
             "is empty", "is not empty", "greater than", "less than", "between", "is valid URL", "is invalid URL"]
MAX_RESOLVED_TEXT = 64_000
TOKEN = re.compile(r"\{([a-zA-Z][a-zA-Z0-9_-]{0,49})\}")


class Mapping(BaseModel):
    id: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,49}$")
    name: str = Field(min_length=1, max_length=100)
    type: Literal["column", "cell", "range", "constant", "template", "combined", "sequence"]
    source: str = Field(default="", max_length=10000)
    default: str = Field(default="", max_length=10000)
    enabled: bool = True
    role: Literal["input", "output", "metadata"] = "input"
    validation: Literal["", "required", "url", "number"] = ""


class Condition(BaseModel):
    field: str
    operator: str
    value: str = Field(default="", max_length=10000)
    end: str = Field(default="", max_length=10000)


class Step(BaseModel):
    action: Literal["audit", "queue_video", "queue_download"]
    enabled: bool = True


class Workflow(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=4000)
    source_id: int = Field(gt=0)
    sheet: int = Field(ge=0)
    target: str = Field(default="*", max_length=2000)
    header: int = Field(ge=0)
    start: int = Field(ge=1)
    fields: list[Mapping] = Field(default_factory=list, max_length=64)
    bindings: dict[str, str] = Field(default_factory=dict, max_length=12)
    conditions: list[Condition] = Field(default_factory=list, max_length=64)
    group: Literal["AND", "OR"] = "AND"
    actions: list[Step] = Field(default_factory=list, max_length=3)
    batch_size: Literal[1, 3, 5, 10] = 1
    concurrency: int = Field(default=1, ge=1, le=10)
    output_dir: str = Field(default="", max_length=240)
    filename_template: str = Field(default="", max_length=120)
    instructions: str = Field(default="", max_length=4000)

    @model_validator(mode="after")
    def validate_structure(self):
        ids = [field.id for field in self.fields]
        if len(set(ids)) != len(ids):
            raise ValueError("Field IDs must be unique.")
        if self.start <= self.header or self.concurrency > self.batch_size:
            raise ValueError("Data must start after the header and concurrency cannot exceed batch size.")
        return self


def valid_url(value):
    try:
        url = urlsplit(value)
        return bool(url.scheme in {"http", "https"} and url.hostname and url.username is None
                    and (url.port is None or url.port > 0) and not any(c.isspace() for c in value))
    except ValueError:
        return False


def numeric(value):
    try:
        result = Decimal(value)
        return result if result.is_finite() else None
    except InvalidOperation:
        return None


def matches(rule, value):
    compare = {
        "equals": lambda: value == rule.value,
        "does not equal": lambda: value != rule.value,
        "contains": lambda: rule.value in value,
        "does not contain": lambda: rule.value not in value,
        "starts with": lambda: value.startswith(rule.value),
        "ends with": lambda: value.endswith(rule.value),
        "is empty": lambda: not value.strip(),
        "is not empty": lambda: bool(value.strip()),
        "is valid URL": lambda: valid_url(value),
        "is invalid URL": lambda: not valid_url(value),
    }
    if rule.operator in compare:
        return compare[rule.operator]()
    a, b, c = numeric(value), numeric(rule.value), numeric(rule.end)
    if a is None or b is None:
        return False
    if rule.operator == "between":
        return c is not None and b <= a <= c
    return a > b if rule.operator == "greater than" else a < b


def render_template(template, values):
    size = len(TOKEN.sub("", template)) + sum(len(values[key]) for key in TOKEN.findall(template))
    if size > MAX_RESOLVED_TEXT:
        raise ValueError("A resolved template exceeds 64,000 characters.")
    return TOKEN.sub(lambda match: values[match[1]], template)


def compile_fields(config, height, width):
    resolved, references = {}, {}
    for field in config.fields:
        if not field.enabled:
            continue
        source = field.source
        if field.type in {"column", "cell", "range"}:
            source = source.strip().upper()
            pattern = {"column": r"[A-Z]{1,3}", "cell": r"[A-Z]{1,3}[0-9]+",
                       "range": r"[A-Z]{1,3}[0-9]+:[A-Z]{1,3}[0-9]+"}[field.type]
            if not re.fullmatch(pattern, source):
                raise ValueError(f"{field.name} requires a {field.type} reference.")
            top, bottom, left, right = bounds(source, height, width)[0]
            if left != right:
                raise ValueError("Mapped ranges must occupy one column.")
            references[field.id] = source
            if field.type == "cell":
                read = lambda sheet, row, values, index, r=top, c=left: cell(sheet, r, c)
            else:
                read = lambda sheet, row, values, index, t=top, b=bottom, c=left: cell(sheet, row, c) if t <= row <= b else ""
        elif field.type in {"template", "combined"}:
            keys = TOKEN.findall(source) if field.type == "template" else source.split()
            if not keys or any(key not in resolved for key in keys) or (
                    field.type == "template" and re.search(r"[{}]", TOKEN.sub("", source))):
                raise ValueError(f"{field.name} must reference preceding enabled fields using their IDs.")
            if field.type == "template":
                read = lambda sheet, row, values, index, s=source: render_template(s, values)
            else:
                read = lambda sheet, row, values, index, ks=keys: " ".join(values[key] for key in ks)
        elif field.type == "sequence":
            if not re.fullmatch(r"[0-9]{1,8}", source):
                raise ValueError("Generated numbering requires an explicit starting sequence.")
            read = lambda sheet, row, values, index, first=int(source): format_sequence(str(first + index))
        else:
            read = lambda sheet, row, values, index, value=source: value
        resolved[field.id] = (field, read)
    return resolved, references


def execution_preview(config, sheet, project, *, overrides=None):
    height, width = len(sheet["rows"]), sheet["width"]
    if config.header > height or config.start > height + 1:
        raise ValueError("Header or data start is outside the worksheet.")
    if config.filename_template:
        from output_paths import workflow_video_path
        from pathlib import Path
        workflow_video_path("01", "Title", project["prefix"], Path("."), config.filename_template)
    actions = [step.action for step in config.actions if step.enabled]
    queues = [action for action in actions if action.startswith("queue_")]
    if not actions or len(set(actions)) != len(actions) or len(queues) > 1 or (queues and actions[-1] != queues[0]):
        raise ValueError("Enable at least one action. Use at most one queue action and place it last.")
    required = ACTIONS[queues[0]]["inputs"] if queues else []
    fields, references = compile_fields(config, height, width)
    bindings = config.bindings
    if (any(key not in bindings for key in required) or any(key not in set(required) | {"label", "title", "notebook_url"} for key in bindings)
            or any(key not in fields for key in bindings.values())
            or len({bindings[key] for key in required}) != len(required)):
        raise ValueError("Bind each required action input to a distinct enabled field.")
    columns = {letter(index): index for index in range(1, width + 1)}
    for rule in config.conditions:
        if rule.operator not in OPERATORS or (rule.field not in fields and rule.field not in columns):
            raise ValueError("Conditions require an enabled field ID or column letter and a supported operator.")
        if rule.operator in {"greater than", "less than", "between"} and (
                numeric(rule.value) is None or (rule.operator == "between"
                and (numeric(rule.end) is None or numeric(rule.end) < numeric(rule.value)))):
            raise ValueError("Provide numeric condition bounds in ascending order.")
    selection = selected_cells(bounds(config.target, height, width))
    selection_by_row = defaultdict(list)
    for row, column in selection:
        selection_by_row[row].append(column)
    row_numbers = sorted(row for row in selection_by_row if row >= config.start)
    included, invalid, excluded, seen = [], [], 0, set()
    total_text = 0
    for row in row_numbers:
        if not any(value not in ("", None) for value in sheet["rows"][row - 1]):
            excluded += 1
            continue
        values = {}
        findings = []
        index = len(included) + len(invalid)
        for key, (field, read) in fields.items():
            values[key] = value = read(sheet, row, values, index) or field.default
            total_text += len(value)
            if len(value) > MAX_RESOLVED_TEXT or total_text > 8_000_000:
                raise ValueError("Resolved inputs exceed processing limits. Shorten fields or select fewer rows.")
            checks = {"required": bool(value.strip()), "url": valid_url(value), "number": numeric(value) is not None}
            if field.validation and not checks[field.validation]:
                findings.append(f"{field.name} failed {field.validation} validation.")
        checks = [matches(rule, values[rule.field] if rule.field in values else cell(sheet, row, columns[rule.field]))
                  for rule in config.conditions]
        if checks and not (all(checks) if config.group == "AND" else any(checks)):
            excluded += 1
            continue
        inputs = {key: values[field] for key, field in bindings.items()}
        if overrides and row in overrides:
            inputs.update(overrides[row])
        if queues:
            try:
                raw_sequence = inputs["sequence"].strip()
                integral = re.fullmatch(r"([0-9]{1,9})\.0+", raw_sequence)
                seq = inputs["sequence"] = format_sequence(integral[1] if integral else raw_sequence)
                if len(seq) > 9 or int(seq) in seen:
                    raise ValueError("Sequence is duplicate or exceeds nine digits.")
                if queues[0] == "queue_video":
                    inputs["source_url"] = inputs["source_url"].strip()
                    TestRecord(project["prefix"], seq, inputs.get("label", ""), inputs["source_url"], inputs["prompt"])
                value = (inputs.get("notebook_url") or "").strip()
                if value or queues[0] == "queue_download":
                    from notebook_workflow import notebook_url
                    canonical = notebook_url(value) if valid_url(value) else None
                    if canonical is None:
                        raise ValueError("Enter a valid NotebookLM notebook URL.")
                    inputs["notebook_url"] = canonical
                elif "notebook_url" in inputs:
                    inputs["notebook_url"] = ""
                seen.add(int(seq))
            except ValueError as error:
                findings.append(str(error))
        record = dict(row=row, values=values, inputs=inputs, findings=findings)
        (invalid if findings else included).append(record)
    audit = {}
    if "audit" in actions:
        chosen = {record["row"] for record in included + invalid}
        duplicates = defaultdict(list)
        missing = defaultdict(int)
        for row in sorted(chosen):
            columns_in_row = sorted(selection_by_row[row])
            values = tuple((c, cell(sheet, row, c)) for c in columns_in_row)
            duplicates[values].append(row)
            for column, value in values:
                if not value.strip():
                    missing[letter(column)] += 1
        audit = dict(duplicate_rows=[rows for rows in duplicates.values() if len(rows) > 1],
                     missing_cells=dict(missing))
    return dict(config=config.model_dump(), worksheet=sheet["name"], audit=audit, project=project["name"], actions=actions,
                references=references, condition_references=[rule.field for rule in config.conditions if rule.field in columns],
                output_dir=project["output_dir"], filename_template="NN-PREFIX-Video Title.mp4",
                included=included, excluded=excluded, invalid=invalid, summary=sheet["summary"],
                selection=dict(rows=len({r for r, _ in selection}), columns=len({c for _, c in selection}), cells=len(selection)))


TEMPLATES = [
    dict(name="FBE Blog to Short Video", worksheet="Reels FBE",
         columns={"label": "A", "source_url": "B", "sequence": "C", "prompt": "D", "notebook_url": "F"},
         action="queue_video"),
    dict(name="Download Existing Videos", columns={"sequence": "C", "notebook_url": "F"}, action="queue_download"),
    dict(name="Spreadsheet Data Audit", columns={}, action="audit"),
    dict(name="Blank Custom Workflow", columns={}, action=None),
]


def suggest(instructions):
    columns = {}
    for match in re.finditer(
        r"(?i)column\s+([A-Z]{1,3})\s+as\s+(?:the\s+)?(article URL|source URL|prompt|sequence|numbering|notebook URL)",
        instructions,
    ):
        key = {"article url": "source_url", "source url": "source_url", "prompt": "prompt",
               "sequence": "sequence", "numbering": "sequence", "notebook url": "notebook_url"}[match[2].lower()]
        columns.setdefault(key, []).append(match[1].upper())
    action = None
    if re.search(r"(?i)\bdownload\b.*\bexisting\b|\bexisting\b.*\bdownload\b", instructions):
        action = "queue_download"
    elif re.search(r"(?i)\bgenerate\b.*\bvideo", instructions):
        action = "queue_video"
    elif re.search(r"(?i)\b(audit|analyse|analyze)\b", instructions):
        action = "audit"
    target = re.search(r"(?i)\brows\s+(\d+)\s*[-–]\s*(\d+)", instructions)
    return dict(origin="Rule-based", columns={key: values[0] for key, values in columns.items() if len(set(values)) == 1},
                action=action, target=f"{target[1]}:{target[2]}" if target else None,
                ambiguities=[key for key, values in columns.items() if len(set(values)) != 1],
                guidance="Review all suggestions. Add unsupported conditions, parameters and references manually.")
