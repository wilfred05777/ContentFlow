import csv
import io
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen

from records import TestRecord, format_sequence

FBE_SHEET = "https://docs.google.com/spreadsheets/d/161mVhebRmFm-s1Vl9RFcXOoG-Bsg95Ma545Rawh2yh0/edit?usp=sharing"
DEFAULT_COLUMNS = {"blog_keyword": "A", "blog_url": "B", "sequence": "C", "prompt": "D"}


def column_index(column: str) -> int:
    if not re.fullmatch("[A-Z]{1,3}", column):
        raise ValueError("Column mapping must use letters A through ZZZ.")
    index = 0
    for letter in column:
        index = index * 26 + ord(letter) - ord("A") + 1
    return index - 1


def parse_rows(rows, prefix: str, columns: dict, header: bool = True) -> dict:
    indexes = {field: column_index(columns[field]) for field in DEFAULT_COLUMNS}
    if len(set(indexes.values())) != len(indexes):
        raise ValueError("Column mappings must be distinct.")
    records, errors, seen = [], [], set()
    for line, row in enumerate(rows, 1):
        if line == 1 and header:
            continue
        fields = {key: str(row[i]) if i < len(row) else "" for key, i in indexes.items()}
        if not any(value.strip() for value in fields.values()):
            continue
        try:
            fields["sequence"] = format_sequence(fields["sequence"])
            fields["blog_url"] = fields["blog_url"].strip()
            TestRecord(project_prefix=prefix, **fields)
            if len(fields["sequence"]) > 9:
                raise ValueError("Sequence must contain at most nine digits.")
            identity = int(fields["sequence"])
            if identity in seen:
                raise ValueError("Duplicate sequence.")
            seen.add(identity)
            records.append({"record_id": str(line), **fields})
        except ValueError as error:
            errors.append({"row": line, "error": str(error)})
    return {"records": records, "errors": errors}


def parse_csv(text: str, prefix: str, columns: dict, header: bool = True) -> dict:
    try:
        return parse_rows(csv.reader(io.StringIO(text.removeprefix("\ufeff"), newline=""), strict=True),
                          prefix, columns, header)
    except csv.Error:
        raise ValueError("Invalid CSV quoting.") from None


def read_google_rows(spreadsheet: str, worksheet: str, access_token: str) -> list:
    url = urlsplit(spreadsheet)
    match = re.fullmatch(r"/spreadsheets/d/([\w-]+)(?:/.*)?", url.path)
    if url.scheme != "https" or url.netloc != "docs.google.com" or not match:
        raise ValueError("Expected a Google Sheets spreadsheet URL.")
    if not worksheet.strip() or not access_token.strip():
        raise ValueError("Worksheet and authorized read-only OAuth token are required.")
    sheet_range = quote("'" + worksheet.replace("'", "''") + "'", safe="")
    query = urlencode({"majorDimension": "ROWS", "valueRenderOption": "FORMATTED_VALUE"})
    request = Request(
        f"https://sheets.googleapis.com/v4/spreadsheets/{match[1]}/values/{sheet_range}?{query}",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    try:
        with urlopen(request, timeout=20) as response:
            return json.load(response).get("values", [])
    except HTTPError as error:
        raise ValueError(f"Google Sheets returned HTTP {error.code}. Check OAuth scope and sharing.") from None
    except (URLError, TimeoutError):
        raise ValueError("Could not reach the Google Sheets API.") from None
