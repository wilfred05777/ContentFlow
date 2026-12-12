"""Bounded, coordinate-preserving worksheet ingestion and selection."""
import csv
import io
import re
from collections import Counter
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter, range_boundaries
from openpyxl.utils.exceptions import InvalidFileException
from defusedxml.ElementTree import fromstring
from defusedxml.common import DefusedXmlException
from xml.etree.ElementTree import ParseError

from spreadsheet_reader import column_index

MAX_FILE = 5_000_000
MAX_ROWS = 10_000
MAX_COLUMNS = 128
MAX_CELLS = 250_000


def text_value(value):
    return "" if value is None else str(value)


def worksheet(name, rows, details=None):
    width = max(map(len, rows), default=0)
    if len(rows) > MAX_ROWS or width > MAX_COLUMNS or len(rows) * width > MAX_CELLS:
        raise ValueError("Worksheet exceeds the row, column or cell limit.")
    nonblank = [(i, row) for i, row in enumerate(rows, 1) if any(v not in (None, "") for v in row)]
    candidates = [
        i for i, row in nonblank[:5]
        if len(tokens := [v for v in row if v not in ("", None)]) > 1
        and all(isinstance(v, str) and re.fullmatch(r"[\w -]{1,64}", v) for v in tokens)
        and len(set(tokens)) == len(tokens)
    ]
    header = candidates[0] if candidates and nonblank and candidates[0] == nonblank[0][0] else 0
    records = [(i, row) for i, row in nonblank if i > header]
    counts = Counter(tuple(text_value(value) for value in row) + ("",) * (width - len(row))
                     for _, row in records)
    profiles = []
    for c in range(width):
        values = [row[c] for _, row in records if c < len(row) and row[c] not in (None, "")]
        texts = [text_value(v) for v in values]
        profiles.append(dict(column=letter(c + 1), missing=len(records) - len(values),
                             types=dict(Counter(type(v).__name__ for v in values)),
                             urls=sum(bool(re.match(r"https?://", t, re.I)) for t in texts),
                             notebooks=sum(bool(re.match(r"https://(?:notebooklm|notebook)\.google\.com/notebook/", t, re.I))
                                           for t in texts),
                             sequences=sum(bool(re.fullmatch(r"[0-9]+", t)) for t in texts),
                             long_text=sum(len(t) >= 100 or "\n" in t for t in texts),
                             video_paths=sum(t.lower().endswith(".mp4") for t in texts)))
    return dict(name=name, rows=rows, width=width, header=header, start=header + 1, candidates=candidates,
                details=details or {}, summary=dict(rows=len(rows), populated_rows=len(nonblank), populated_records=len(records), blank_rows=len(rows) - len(nonblank),
                duplicate_rows=sum(n - 1 for n in counts.values()),
                inconsistent_widths=len({len(row) for _, row in nonblank}) > 1, columns=profiles))


def delimited(raw, suffix):
    try:
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            value = raw.decode("utf-16")
        else:
            try:
                value = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                value = raw.decode("cp1252")
        if "\x00" in value:
            raise ValueError("Text file contains NUL bytes.")
        delimiter = "\t" if suffix == ".tsv" else ","
        if suffix == ".csv":
            try:
                delimiter = csv.Sniffer().sniff(value[:8192], delimiters=",;\t").delimiter
            except csv.Error:
                pass
        rows = []
        reader = csv.reader(io.StringIO(value, newline=""), delimiter=delimiter, strict=True)
        for row in reader:
            rows.append(row)
            if len(rows) > MAX_ROWS or len(row) > MAX_COLUMNS:
                raise ValueError("Text worksheet exceeds the row or column limit.")
        return worksheet("Sheet 1", rows)
    except (UnicodeError, csv.Error):
        raise ValueError("Invalid text encoding or malformed delimited record.") from None


def xlsx(raw):
    try:
        with ZipFile(io.BytesIO(raw)) as archive:
            entries = archive.infolist()
            if (len(entries) > 1000 or sum(e.file_size for e in entries) > 25_000_000
                    or any(e.flag_bits & 1 or e.filename.lower().endswith("vbaproject.bin") for e in entries)
                    or len({e.filename for e in entries}) != len(entries)):
                raise ValueError("Unsafe or oversized XLSX archive.")
            # Check declared merges before openpyxl expands them into individual cells.
            for entry in entries:
                if entry.filename.endswith((".xml", ".rels")):
                    root = fromstring(archive.read(entry))
                    for tag in root.iter():
                        if tag.tag.rsplit("}", 1)[-1] == "mergeCell":
                            left, top, right, bottom = range_boundaries(tag.attrib["ref"])
                            if right > MAX_COLUMNS or bottom > MAX_ROWS or (right-left+1)*(bottom-top+1) > MAX_CELLS:
                                raise ValueError("Merged range exceeds the XLSX limits.")
        workbook = load_workbook(io.BytesIO(raw), read_only=False, keep_links=False)
        cached = load_workbook(io.BytesIO(raw), read_only=False, data_only=True, keep_links=False)
        try:
            sheets, budget = [], MAX_CELLS
            if len(workbook.worksheets) > 30:
                raise ValueError("Workbooks may contain at most 30 worksheets.")
            for sheet in workbook.worksheets:
                width, height = sheet.max_column, sheet.max_row
                budget -= width * height
                if width > MAX_COLUMNS or height > MAX_ROWS or budget < 0:
                    raise ValueError("Workbook exceeds the row, column or cell limit.")
                rows, details = [], {}
                for cells in sheet.iter_rows():
                    values = []
                    for cell in cells:
                        value, attributes = cell.value, {}
                        if cell.data_type == "f":
                            value = cached[sheet.title][cell.coordinate].value
                            attributes.update(formula=str(cell.value), missing_cache=value is None)
                        if getattr(cell, "hyperlink", None):
                            attributes["hyperlink"] = cell.hyperlink.target or cell.hyperlink.location
                        if attributes:
                            details[cell.coordinate] = attributes
                        if value is not None and not isinstance(value, (str, bool, int, float)):
                            value = str(value)
                        values.append(value)
                    rows.append(values)
                sheets.append(worksheet(sheet.title, rows, details))
            return sheets
        finally:
            workbook.close()
            cached.close()
    except (BadZipFile, InvalidFileException, DefusedXmlException, ParseError, KeyError, OSError, TypeError):
        raise ValueError("Invalid XLSX workbook.") from None


def read_upload(suffix, raw):
    if not raw or len(raw) > MAX_FILE:
        raise ValueError("Each file must contain 1 byte to 5 MB.")
    if suffix == ".xlsx":
        return xlsx(raw)
    if suffix in {".csv", ".tsv"}:
        return [delimited(raw, suffix)]
    raise ValueError("Choose a CSV, TSV or XLSX file.")


def letter(index):
    return get_column_letter(index)


def bounds(expression, height, width):
    """Convert worksheet-relative selections into inclusive rectangles."""
    expression = re.sub(r"(?i)\s+and\s+", ",", expression)
    if not height or not width:
        if expression.strip() in ("", "*"):
            return []
        raise ValueError("The worksheet has no cells to select.")
    rectangles = []
    parts = expression.upper().replace("–", "-").split(",")
    if len(parts) > 200:
        raise ValueError("Select at most 200 ranges.")
    for part in parts:
        token = re.sub(r"\s+", "", part)
        token = re.sub(r"^(ROWS?|COLUMNS?|CELL)", "", token)
        if token in ("*", "") and len(parts) == 1:
            rectangles.append((1, height, 1, width))
            continue
        match = re.fullmatch(r"([A-Z]{0,3})([0-9]{0,5})(?:[:-]([A-Z]{0,3})([0-9]{0,5}))?", token)
        if not match or not any(match.groups()):
            raise ValueError(f"Invalid selection: {part}.")
        a, r, b, s = match.groups()
        if (b is not None and (bool(a) != bool(b) or bool(r) != bool(s))) or not (a or r):
            raise ValueError(f"Incompatible endpoints: {part}.")
        rect = (int(r) if r else 1, int(s or r) if r else height,
                column_index(a) + 1 if a else 1, column_index(b or a) + 1 if a else width)
        if not (1 <= rect[0] <= rect[1] <= height and 1 <= rect[2] <= rect[3] <= width):
            raise ValueError(f"Selection is outside the worksheet or reversed: {part}.")
        rectangles.append(rect)
    return rectangles


def selected_cells(rectangles):
    return {(r, c) for top, bottom, left, right in rectangles
            for r in range(top, bottom + 1) for c in range(left, right + 1)}


def cell(sheet, row, column):
    values = sheet["rows"][row - 1]
    return text_value(values[column - 1]) if column <= len(values) else ""
