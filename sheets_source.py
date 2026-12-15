"""Read-only Google Sheets API adapter using a process-local OAuth access token."""
import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from urllib.request import Request, urlopen

from datasets import MAX_COLUMNS, MAX_ROWS, letter, worksheet


def spreadsheet_identity(url):
    parts = urlsplit(url)
    match = re.fullmatch(r"/spreadsheets/d/([A-Za-z0-9_-]{1,200})(?:/edit)?/?", parts.path)
    if parts.scheme != "https" or parts.netloc != "docs.google.com" or not match:
        raise ValueError("Enter a Google Sheets sharing URL.")
    gids = parse_qs(parts.query).get("gid", []) + parse_qs(parts.fragment).get("gid", [])
    if gids and (len(set(gids)) > 1 or not re.fullmatch(r"[0-9]{1,10}", gids[0])):
        raise ValueError("Invalid or ambiguous worksheet gid.")
    return match[1], int(gids[0]) if gids else None


def get(path, parameters, connection=None, *, rejected=None):
    token = connection.access_token(rejected=rejected) if connection else os.environ.get("CONTENTFLOW_SHEETS_ACCESS_TOKEN", "").strip()
    if not token:
        raise ValueError("Start ContentFlow with an authorized read-only OAuth access token.")
    request = Request("https://sheets.googleapis.com/v4/spreadsheets/" + path + "?" + urlencode(parameters),
                      headers={"Authorization": "Bearer " + token})
    try:
        with urlopen(request, timeout=20) as response:
            raw = response.read(10_000_001)
        if len(raw) > 10_000_000:
            raise ValueError("Google Sheets response exceeds 10 MB.")
        return json.loads(raw)
    except HTTPError as error:
        if error.code == 401 and connection and rejected is None:
            return get(path, parameters, connection, rejected=token)
        messages = {
            401: "Google authorization expired. Reconnect your Google Account.",
            403: "Access denied. Check spreadsheet sharing and whether the Sheets API is enabled. If Workspace blocks access, ask your administrator to review this OAuth app.",
            404: "Spreadsheet or worksheet not found. Verify the URL and sharing.",
            429: "Google Sheets request limit reached. Wait before refreshing.",
        }
        raise ValueError(messages.get(error.code, f"Google Sheets returned HTTP {error.code}.")) from None
    except (URLError, TimeoutError):
        raise ValueError("Could not reach the Google Sheets API.") from None


def discover(url, connection=None):
    identity, gid = spreadsheet_identity(url)
    result = get(identity, {"fields": "properties(title),sheets(properties(sheetId,title,sheetType,gridProperties))"}, connection)
    return result["properties"]["title"], gid, [item["properties"] for item in result.get("sheets", [])
                                                if item["properties"]["sheetType"] == "GRID"]


def fetch_worksheets(url, gids, connection=None):
    identity, _ = spreadsheet_identity(url)
    name, _, tabs = discover(url, connection)
    by_gid = {tab["sheetId"]: tab for tab in tabs}
    if not gids or len(set(gids)) != len(gids) or not set(gids) <= by_gid.keys():
        raise ValueError("Choose available worksheets without duplicates.")
    sheets = []
    total = 0
    for gid in gids:
        tab = by_gid[gid]
        grid = tab["gridProperties"]
        rows = min(MAX_ROWS + 1, grid["rowCount"])
        cols = min(MAX_COLUMNS + 1, grid["columnCount"])
        area = "'" + tab["title"].replace("'", "''") + f"'!A1:{letter(cols)}{rows}"
        data = get(identity + "/values/" + quote(area, safe=""), {"valueRenderOption": "FORMATTED_VALUE"}, connection)
        sheet = worksheet(tab["title"], data.get("values", []))
        total += len(sheet["rows"]) * sheet["width"]
        if total > 250_000:
            raise ValueError("Selected worksheets exceed the combined 250,000-cell limit.")
        sheet["gid"] = gid
        sheet["summary"].update(grid_rows=grid["rowCount"], bounded_read=rows < grid["rowCount"] or cols < grid["columnCount"])
        sheets.append(sheet)
    return name, sheets


def fetch_worksheet(url, gid, connection=None):
    name, sheets = fetch_worksheets(url, [gid], connection)
    return name, sheets[0]


def public_sheet(url, gids=None):
    """Anonymous, explicitly selected tab. Never attach an OAuth token or browser cookies."""
    from datasets import MAX_FILE, delimited
    identity, gid = spreadsheet_identity(url)
    if gids:
        if len(gids) != 1 or (gid is not None and gid != gids[0]):
            raise ValueError("Choose one public worksheet.")
        gid = gids[0]
    if gid is None:
        raise ValueError("Copy the worksheet URL including its gid.")
    endpoint = f"https://docs.google.com/spreadsheets/d/{identity}/export?format=csv&gid={gid}"
    try:
        with urlopen(endpoint, timeout=20) as response:
            host = urlsplit(response.geturl())
            if (host.scheme != "https" or not (host.hostname == "docs.google.com" or
                    (host.hostname or "").endswith(".googleusercontent.com"))
                    or response.headers.get_content_type() != "text/csv"):
                raise ValueError("Private or unavailable worksheet. Connect Google Sheets to read it.")
            raw = response.read(MAX_FILE + 1)
    except (URLError, TimeoutError):
        raise ValueError("Public export unavailable. Check access or connect Google Sheets.") from None
    if len(raw) > MAX_FILE:
        raise ValueError("Public CSV exceeds the file limit.")
    sheet = delimited(raw, ".csv")
    sheet.update(name=f"Worksheet {gid}", gid=gid, public=True)
    return f"Public spreadsheet {identity[:10]}", [sheet]
