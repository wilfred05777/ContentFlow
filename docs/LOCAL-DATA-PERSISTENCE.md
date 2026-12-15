# Local production storage

The Windows dashboard uses data/contentflow.db in live mode and data/contentflow-demo.db in demo mode. Profile selection and Sheets authorization are independent of these databases. Protect the data directory and exports as client records. SQLite data and backups are local plaintext. OAuth credentials are separately encrypted with Windows DPAPI.

## Saved sources

* CSV, TSV, XLSX and manual rows use the existing upload parser and project fingerprint. Uploading identical bytes reuses the saved source. Changed uploads are separate snapshots.
* Google imports use the spreadsheet ID and worksheet gid. Public CSV needs a worksheet link containing the gid and uses generated workbook and tab labels because CSV lacks those names. Authorized discovery supplies original titles. No API writes to Sheets.
* Source JSON retains cell values, header and physical order. Uploads retain original bytes. Worksheet settings store import and last refresh times, the initial link and latest preview mapping. Previously unrecorded legacy import times remain unknown.
* Preview saves mapping independently of approval. Production evaluates the whole worksheet with that mapping or suggested columns. Unmapped rows require review. The dashboard uses the approved job inputs for registered work. Blank rows are excluded.
* SQLite assigns a UUID per worksheet row. Jobs link to these IDs. Unchanged rows follow exact moves during refresh. Same-position corrections retain their identity. Simultaneous moves and edits cannot always be distinguished from replacements without an immutable source key. Review changed rows before approval. Duplicate matches or orphaned overrides can stop a refresh. A changed row hash prevents applying a stale edit until reviewed. Approved snapshots remain immutable. Changed pending inputs can require manual reconciliation.
* Production dates use download time or last job update in UTC. Unprocessed rows have no job date. The report includes local paths and exact prompts. Import CSV as text in spreadsheet software to avoid formula interpretation and preserve leading zeros. Downloads rechecks file availability and MP4 structure separately from historical completion.

## Upgrade and recovery

With the dashboard stopped, start the desired mode. Before first schema upgrade, SQLite makes a sibling .pre-v033.db backup, verifies integrity and uses an atomic migration. A unique suffix protects an existing backup. The three additional tables are production_records, worksheet_settings and profile_checks. Original jobs, events, overrides, approved plans and source payloads remain in place. The server preserves interrupted jobs for manual review.

For recovery, stop the dashboard, preserve the current database and sidecars separately and verify the intended backup with SQLite integrity_check before restoring under the corresponding mode and version. Never interchange live and demo data. Database backups do not include the Chrome folders, OAuth vault or MP4 files. Preserve those separately.

