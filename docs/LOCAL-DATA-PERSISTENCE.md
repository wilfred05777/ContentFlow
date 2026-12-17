# Local production storage

## 0.4.0 architecture

Data management stays in datasets, quick_video, production and workspace_api. Worksheet mappings persist separately from approval. The last approved source remains the default, with a preview fallback. Imported video URLs, locations, status and metadata are informational. They cannot establish notebook ownership or completion.

Notebook connections and Companion verify identity independently of Sheets OAuth. The dashboard checks selected rows using the same approval validation as execution. Readiness never claims jobs. BatchManager repeats checks under BEGIN IMMEDIATE and JobStore persists checkpoints and events. Batch ownership and the original execution snapshot govern retries. A queue approval covers one plan per Start click. Account changes require fresh approval.

Availability observations use events with status availability and an account, profile, matched service wording, detection time and optional explicit UTC reset. Only an operator review clears a recorded generation hold. Submission and artifact counts are observations, never a quota estimate. Provider messages without a timezone-qualified absolute reset remain unknown.

Download validation uses the existing MP4 container checks and optional FFprobe video inspection for live batch publication. SHA-256 is recorded as a job event. A missing file re-enters recovery at video_ready only inside an approved batch transaction. An existing file at a saved transfer path is validated before reuse. Conflicts require review. All additions use the existing schema. No v0.4 DDL, data rewrite or production migration is needed.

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

