# ContentFlow

## 0.4.4 - Automatic Short generation and notebook recovery

Use the 0.4.4 dashboard and Chrome Companion together. Stop an idle dashboard with Ctrl+C. A browser refresh alone can display the new HTML while the older Python process still serves the API. Restart in PowerShell.

~~~powershell
Set-Location 'C:\AI-Development\ContentFlow'
.\.venv\Scripts\python.exe .\dashboard.py --live
~~~

In the original authorized Chrome profile, open chrome://extensions and reload the existing unpacked ContentFlow Chrome Companion from C:\AI-Development\ContentFlow\chrome_extension. Confirm 0.4.4. Preserve the original extension ID, storage and Sheets grant. Open or hard-refresh http://127.0.0.1:8765/ in that profile. Click the Companion toolbar icon on the dashboard to pair or restore a missing content script. Select Verify current workspace, sign in manually if prompted and keep the Notebook homepage in the same window. Compare the Chrome and Notebook addresses with the intended authorized account. Sheets authorization is independent.

Open Connection diagnostics in section 3. Both the backend and extension should report 0.4.4, both adapter fields should read notebook-v3, pairing should be connected and the heartbeat should advance. A matching Notebook identity alone cannot authorize execution. An older worker may report notebook-v1 or omit its version. If the backend is unknown restart Python. If the reported protocol differs, reload the correct unpacked extension and click its toolbar icon on the dashboard. Reconnect browser issues a new session challenge. Verify current workspace requests a new observation. Approval is cleared during verification.

### Connection recovery

A heartbeat older than 25 seconds disables execution. The dashboard checks again on return to the tab. After 10 minutes without reports the server discards the session. A server restart also discards sessions. A rejected token or expired session triggers a fresh challenge while idle. Reconnect browser does this manually without reloading the page. Eligible Quick Start checks survive in-place reconnection. A changed worksheet, project switch or full page reload can require reselection. Review the new preview and approve again. Never reload an active batch to retry a submission. If interrupted, inspect Production Queue and the existing notebook before resuming. Do not switch accounts to work around a restriction.

Pairing uses extension local storage. The verification tab and token use session storage. A worker restart can reuse them, but an interrupted execution tab or command may require manual reconciliation. The server records state changes, late heartbeats, adapter compatibility and rejected credentials without logging their values.

### Resume an approved notebook

Open Production Queue, clear the selection and select only the unfinished job with the saved Notebook URL. Confirm its account, project, sequence, blog URL, destination and mapped prompt. For Reels FBE the prompt is column D (PROMPT erdo). Keep standard timing and leave Generate later unchecked. Click Start selected batch once and confirm the displayed scope. The Companion requires this dashboard click after a restart. Never create a replacement batch for an ambiguous submission.

ContentFlow opens the imported website title in Sources, waits for Source guide, and verifies the original URL, summary, article and selection. A truncated title or an article link alone cannot establish identity. When the guide replaces the list, the same stable source ID can link the verified row to its detail view. An existing guide is reused. An untitled notebook can proceed.

The worker checks Studio for existing video work, opens Video Overview, selects Short and verifies the entire Custom topic before clicking Generate now. It checks the focus choice again after suggestions load. If a later check fails, review the job's event history and diagnostic before resuming. FBE defaults to English with producer notes off. The job records submission intent before the click and a separate event after it. Only a generating or completed artifact confirms submission. An unresolved intent resumes monitoring without a second click. Check the saved MP4 and numbered filename after completion.

## 0.4.1 - Notebook source import (historical)

Stop the dashboard with Ctrl+C and reload the existing unpacked Chrome Companion in chrome://extensions. Use the current version listed above. Keep the original profile and extension data. Restart in PowerShell.

~~~powershell
Set-Location 'C:\AI-Development\ContentFlow'
.\.venv\Scripts\python.exe .\dashboard.py --live
~~~

Open http://127.0.0.1:8765/ in that profile, pair the Companion and verify the displayed Notebook email. The v2 adapter is required. Quick Start uses the mapped URL directly. For a registered job open Production Queue, clear previous selections, select only the intended sequence, review its notebook, account and destination, then use Start selected batch and approve. Never reimport a row to recover its notebook.

Source preparation checks for the saved website first, avoids switching an already selected Web mode, and uses a scoped submission button or the Website dialog. Verification requires matching source metadata after processing. A redirect requires explicit evidence of the original URL. Review ambiguous outcomes in the notebook before retrying. The Logs view includes control_diagnostic events with the operation, expected control, candidate count, phase and canonical notebook link. No schema changes.

## 0.4.0 - Local production queue

Start the isolated demo in Windows PowerShell.

~~~powershell
Set-Location 'C:\AI-Development\ContentFlow'
.\.venv\Scripts\python.exe .\dashboard.py --open
~~~

For authorized live use, stop the demo with Ctrl+C, then run the following command.

~~~powershell
.\.venv\Scripts\python.exe .\dashboard.py --live
~~~

Reload the unpacked Companion in chrome://extensions and confirm version 0.4.0. Use http://127.0.0.1:8765/ in the intended Chrome profile. Quick Start saves local uploads and preview mappings without Sheets access. Check both emails and the destination before approval. Production shows validated totals. Production Queue lets you select one plan at a time for recovery and review. No batch starts on application restart.

Read [0.4.0 acceptance and rollback](docs/V0.4-ACCEPTANCE.md) before live testing. Older release notes below describe historical builds. The current release has no new database migration.

ContentFlow is a local-first Windows application for inspecting spreadsheets, building workflows, and queuing NotebookLM Short Video Overviews. Its first client project is Funnel Builders Expert (FBE).

The workflow takes a blog URL, sequence number, and exact prompt as a single record. Each record gets its own notebook and independently monitored video job. Completed videos are validated and saved under the sequence and generated title, for example `01-FBE-How Sales Funnels Book Local Service Clients.mp4`.

ContentFlow accepts CSV, TSV, XLSX and authorized Google Sheets imports. **Reels FBE** in **Funnel Builders Experts** is the initial Sheets reference. Target batch sizes are 1, 3, 5, and 10, gated by feasibility and account limits.

## Project status

Phase 0 is complete. On December 12, 2026 (Manila time), the owner passed the Phase 1D native Windows acceptance test for downloading the existing FBE 01 Short. The probe returned `video_downloaded` via the artifact menu with no fallback. It validated and saved the 5,489,155-byte MP4 as `output/FBE/01-FBE-How Sales Funnels Book Local Service Clients.mp4` and registered SQLite job 1. Open **Funnel Builders Expert → Downloads** to access the existing file. [Phase 1 acceptance record](docs/PHASE-1-FEASIBILITY.md#phase-1d-live-download-acceptance).

Live notebook creation, source import, generation, and batch capacity remain separate acceptance gates. Notebook creation and source import require specific owner approval.

## Run Phase 1 on Windows

The CLI and dashboard create `output/`, `output/FBE/`, `logs/`, and `data/` at startup under the ContentFlow project directory.

From the project directory in PowerShell, with Python 3.14 and Google Chrome installed:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q --basetemp .pytest_cache/phase1
.\.venv\Scripts\python.exe main.py --sign-in-seconds 180
```

Playwright uses the installed Chrome channel. The probe opens a dedicated Chrome window and navigates to the NotebookLM entry point. If sign-in is required, use your authorized Google account directly in that window, then continue to the notebook home screen in the same tab. The console reports the observed state and closes the window when the probe finishes. A confirmed single visible Create notebook match exits with code 0. Timeouts, ambiguous matches and browser or network failures return nonzero.

Chrome stores session data under the ignored `browser_profiles/contentflow/` directory. Keep it private and disable password saving and Chrome sync for this profile. If Google shows an access restriction or a challenge you cannot complete normally, close the probe. See the [Phase 1 findings](docs/PHASE-1-FEASIBILITY.md) for limitations, file inventory, and the next approval gate.

| Document | Purpose |
| --- | --- |
| [AGENTS.md](AGENTS.md) | Project rules and authorization boundaries |
| [Project requirements](docs/PROJECT_REQUIREMENTS.md) | Data contract, workflow, security, and architecture |
| [Development roadmap](docs/DEVELOPMENT_ROADMAP.md) | Phase scope and measurable acceptance criteria |

## Phase 1D existing-video probe

Run in native Windows PowerShell using the existing dedicated Chrome profile. Complete Google sign-in manually if prompted, then return to the FBE 01 reference notebook in the same tab. The probe reports a status and the title when it can identify them.

```powershell
Set-Location 'C:\AI-Development\ContentFlow'
.\.venv\Scripts\python.exe .\main.py --existing-video --sign-in-seconds 180
```

**Run the download command only after Wilfred explicitly approves the live download test.**

```powershell
Set-Location 'C:\AI-Development\ContentFlow'
.\.venv\Scripts\python.exe .\main.py --existing-video --download-approved --diagnose-video --sign-in-seconds 180
```

The download command targets one existing video in the reference notebook. It uses the FBE project's configured output directory, which defaults to `output/FBE/`. It checks the MP4 container and publishes the numbered file without overwriting. It registers the validated file in `data/contentflow.db` and prints the dashboard job ID, full path and file size. A repeat run reuses the validated file at the numbered path. See the [Phase 1 findings](docs/PHASE-1-FEASIBILITY.md) for locator and output limitations.

Every approved download attempt writes a timestamped stage report to `logs/video-download.json`. If the probe fails, `--diagnose-video` also saves available sanitized locator evidence to `logs/video-locators.json`. To collect locator evidence without opening the video, omit `--download-approved`.

The downloader first checks the completed artifact's options menu for a single enabled Download action. The reference probe can use the verified player when the menu has no matching action. Disabled or ambiguous actions stop the attempt. Once a download action has been clicked, the probe waits for that attempt to resolve.

Open the live dashboard from native Windows PowerShell and select **Funnel Builders Expert** and **Downloads**.

```powershell
Set-Location 'C:\AI-Development\ContentFlow'
.\START_CONTENTFLOW.bat --live
```

Downloads lists completed jobs with validated MP4s that are still present on disk. **Open output folder** opens the selected project's configured folder in File Explorer. For another client, set its directory under `output/` in **Projects** or leave the project field blank to use the dashboard's default output directory with the project prefix appended. Demo runs use the same settings under `data/demo/output/`.

## Run ContentFlow 0.3.6 on Windows

Quick Start step 3 defaults to **Current Chrome workspace**. Companion 0.3.6.1 supports approved production through separate job tabs in that same Chrome window. It requires the updated backend, downloads permission and a verified matching account. A missing extension, a mismatch or a disconnected session cannot select the original dedicated browser.

After stopping the previous dashboard with Ctrl+C, run the backend without opening the default browser.

~~~powershell
Set-Location 'C:\AI-Development\ContentFlow'
.\.venv\Scripts\python.exe .\dashboard.py --live
~~~

1. In the intended Chrome profile open chrome://extensions. For an existing installation click **Reload**, allow the new downloads permission and confirm version 0.3.6.1. For a first installation enable Developer mode, select **Load unpacked** and choose C:\AI-Development\ContentFlow\chrome_extension.
2. In that same window open http://127.0.0.1:8765/ and click **ContentFlow Chrome Companion** in Chrome's Extensions menu to pair this profile.
3. Check the Chrome email and click **Verify current workspace**. Return to ContentFlow after the Notebook homepage loads. Confirm both addresses before relying on the observation. Sheets consent is unnecessary.

4. Keep the dashboard and verification tab open. After verification, preview again and select one eligible, explicitly authorized record for the first live check. Review the project, source, actual email, sequence, output and filename before approving. Never use the full selection as a smoke test.
5. Chrome must save to the Windows Downloads folder. The Companion stages an MP4 under Downloads/ContentFlow. ContentFlow validates and copies the file into the project output without replacing an existing file. A second copy remains in Downloads. If the transfer cannot be attributed to the exact notebook, the job stops for review.

See [the installation and verification guide](docs/ACCOUNT-MANAGEMENT.md) for permissions, limitations and troubleshooting. The existing dedicated worker remains available by explicitly enabling **Advanced Tools** in step 3. Never use it to bypass an account restriction.

Quick Start derives the output directory from Projects. If identical spreadsheet data is stored in multiple projects, review ownership before approving. Use the intended project's existing source or upload the original there. Existing jobs and approvals stay with their original project. A mismatched saved plan is blocked.

Quick Start keeps project data separate from Notebook profiles. Select a saved snapshot, upload XLSX, CSV or TSV, or enter records manually. Local review, edits and execution use SQLite even if Sheets authorization expires. Choose a Notebook profile authorized for the selected data before approving a live batch.

Open **Production** for project totals, filtered records and **Export CSV**. The date filter uses UTC. Preview a worksheet in Quick Start to save its mapping. The activity cards summarize local observations across projects. See [account management](docs/ACCOUNT-MANAGEMENT.md), [local storage](docs/LOCAL-DATA-PERSISTENCE.md) and [acceptance](docs/V0.3.3-ACCEPTANCE.md).

Stop the previous dashboard with Ctrl+C before upgrading. Use the existing Windows user. The following commands start the isolated demo. For the production database, use the live command under Google Connections below.

```powershell
Set-Location 'C:\AI-Development\ContentFlow'
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe .\dashboard.py --open
```

Open http://127.0.0.1:8765/ if Windows does not open the page. **Quick Start → Video Automation** opens by default. Demo mode uses a separate database and writes synthetic MP4 fixtures under `data/demo/output/`.

### Process ten FBE spreadsheet records

1. In **Quick Start**, select **Funnel Builders Expert** and **Generate and download new videos**.
2. Choose or upload **Funnel Builders Experts.xlsx** and confirm **Reels FBE**, the recommended worksheet. Review A for topic, B for blog URL, C for sequence, D for prompt and optionally F for an existing notebook URL. Columns E and G are existing video link and video location. Leave the notebook field unassigned when selected records should use new notebooks.
3. Select up to ten eligible sequences for a single batch, or target physical rows such as `8–17` or `2–10, 20–30`. Use **All worksheet records** to review registered records, including the existing blocked job for sequence 07.
4. Set **Batch size** to **10** and **Concurrent jobs** to **1** for the first run. Short Video Overview and automatic downloading are built into this operation. Review the project output directory and numbered filename. Change the destination in Projects before previewing.
5. Select **Preview records**. Search, filter or page through 10, 25, 50 or 100 records at a time. Explicitly select the records to use, individually or through the page and scope controls. Review the planned actions and expand prompts. The completed artifact supplies the final video title used in its filename.
6. Select **Start Batch** and monitor jobs in **Jobs**. Validated files appear in **Downloads** as they finish. Quick Start restores the latest approved settings per project.

Rows per page controls display. Batch size groups selected records into batches of up to ten. Concurrency controls how many jobs run together in one batch. If you select 30 records at batch size 10, ContentFlow saves three groups and starts the first. In Jobs, use **Select visible pending** and **Start selected batch** to continue one saved group at a time. Live starts still require approval for the selected Notebook account.

Jobs in the same project can share a source URL and output folder. Leave existing Notebook URLs blank when those records need new notebooks. If registration fails, the error appears next to **Start Batch** and the selection stays available. See the [0.3.2 acceptance report and Windows restart procedure](docs/V0.3.2-ACCEPTANCE.md).

Selections stay checked as you change pages, filters or screen size. **Select all eligible in scope** includes eligible records hidden by the current search or status filter. Review the selected count and physical rows under **Planned batches** before starting.

Use **Edit** on an unregistered record to save local inputs. Expand an imported field in the editor to restore it, or use **Reset to source values** to reset the row. Use **Review job** to see a registered record's state and saved error. **Refresh from Google Sheets** reads the selected worksheet and flags changed physical rows. Where an imported row conflicts with local edits, review the imported and local values before saving or resetting. Pending approved jobs with changed source rows stop at the start check. Their saved inputs remain available in Jobs.

### Browser sizes and Android access

The responsive dashboard supports mobile-sized Chrome viewports. The Windows server remains bound to `127.0.0.1`. Chrome DevTools device emulation tests layout on the Windows host. A physical Android device requires separately configured, authenticated access over a private network with secure transport. This version provides a browser UI. PWA and native Android delivery remain separate future work. [Responsive test procedure](docs/RESPONSIVE-TESTING.md)

Use **Download existing completed videos only** to open existing notebooks and download their videos. Map the notebook URL and sequence. Provide the exact artifact title if known. Local CSV, XLSX, TSV and manual input work without Google OAuth. Quick Start also offers the read-only Google Sheets connection in live mode. **Open in Workflow Builder** opens the previewed configuration as an editable draft. The full workspace remains in **Advanced Tools**.

### Native Windows live acceptance

Stop the demo server with Ctrl+C and start the live dashboard from native PowerShell under your Windows account.

```powershell
Set-Location 'C:\AI-Development\ContentFlow'
.\.venv\Scripts\python.exe .\dashboard.py --live --open
```

1. Inspect historical Job 1 in FBE **Downloads** and play its existing file.
2. After approval for one different completed notebook, try **Download existing completed videos only** with concurrency 1. Use an unused sequence and the exact artifact title if available. Confirm the selected live rows before starting. Sign in manually in the dedicated Chrome profile if needed. Check the artifact, playback and Downloads registration.
3. After specific approval for creation, source import and generation, try one new Short. Verify the notebook, original source, Short format, exact prompt, resulting video and file. Inspect the saved notebook and Jobs checkpoint before recovering an ambiguous operation.
4. Progress through separately approved batches of 3, 5, then 10 as the service permits. Increase concurrency separately, record how many jobs actually ran together, and stop on account, authentication or quota blockers.

See the [0.2.2 acceptance report](docs/V0.2.2-ACCEPTANCE.md) for local results and the remaining live checks.

### Advanced workspace

1. Choose a project. In **Data Sources**, upload one or more CSV, TSV or XLSX files. Each file is stored independently with its original bytes. Identical files in the same project reuse the existing source.
2. Open **Data Explorer**, choose a worksheet, and adjust the header and first data rows. Enter a selection such as `A2:D20, J2`. Click a row, column or cell to select it. Shift-click adds another range. Search and sort preserve source coordinates.
3. Transfer the selection to **Workflow Builder**. Load a template or add fields, conditions and actions. For text templates, use `{field_id}` for an enabled field earlier in the list. A column or range binding reads the original record row. A fixed cell can supply a shared value.
4. Save a version or preview a draft. Inspect exact per-row inputs and findings. Approve an audit to export its JSON report, or approve a queue plan to add pending jobs. Use **Jobs** to start the selected batch. Existing-video jobs look for a unique completed artifact and can check its exact title when supplied.
5. Open **Downloads** to view validated files and unavailable-file warnings. Live files that pass the local check can be opened in the Windows player. Demo files are synthetic MP4 containers.

The **AI Assistant** uses local English rules to suggest editable configurations. Manual configuration is available for other instructions. For Google Sheets, use the account connection below. The old `CONTENTFLOW_SHEETS_ACCESS_TOKEN` input remains available for the legacy Jobs import. Connected AI providers and Sheets write-back remain pending.

Uploads accept UTF-8, BOM-marked UTF-16 and Windows-1252. CSV supports comma, tab and semicolon detection. Limits are 5 MB per file, 30 XLSX worksheets, 10,000 rows and 128 columns per worksheet, 250,000 cells per file, and 25 MB of uncompressed XLSX entries. Delimited row coordinates count logical records, so a multiline quoted value stays within one row. XLSX formulas are reported with cached values where available. A workflow can select up to 200 independent ranges and queue one browser action per plan.

## Local checkpoints

The code-only checkpoint is `data/contentflow-v0.1-code.zip`. It excludes runtime records, client fixtures, browser profiles, credentials and generated output. The pre-migration SQLite backups are `data/contentflow.pre-v02.db` and `data/contentflow-demo.pre-v02.db`. Keep these backups private. The upgrade adds tables to the existing databases and preserves jobs and download registrations.

The live FBE 01 Download action matched Playwright's computed accessible name. The diagnostics intentionally redact labels outside a fixed allowlist, and their simplified DOM labels can differ from the computed name. The working downloader is unchanged. MP4 validation checks container structure. Playback is a separate acceptance test.

See the [0.2 implementation and acceptance report](docs/V0.2-ACCEPTANCE.md) for the full checklist and Windows regression commands.

## Google Connections in Quick Start

In demo mode, **Continue with Google** shows how to restart in live mode. Stop ContentFlow with Ctrl+C and run these commands from native Windows PowerShell under the Windows account that configured Sheets.

```powershell
Set-Location 'C:\AI-Development\ContentFlow'
.\.venv\Scripts\python.exe .\dashboard.py --live --open
```

1. Open Quick Start at http://127.0.0.1:8765/, select a project, and expand **Optional Google Sheets settings** only for remote Sheets access. For Sheets, reuse the connected account or select **Continue with Google**. Google opens in your system browser for account selection and read-only consent.
2. Use **Switch Sheets account** only when you want to replace the grant. The original grant stays available if you cancel or if Google denies consent. If Google shows **403 access_denied** for an External app in Testing, ask the app owner to add the account under **Google Auth Platform → Audience → Test users**, cancel the pending attempt in ContentFlow, and try again. If Workspace policy blocks access, ask your administrator to review the app. [Google OAuth app states](https://developers.google.com/identity/protocols/oauth2/production-readiness/overview)
3. If the developer client has never been configured on this Windows account, **Continue with Google** opens **Advanced Settings**. The developer enables Sheets API, sets up consent, creates a **Desktop app** client, and saves the downloaded JSON there once. Existing installations reuse the developer configuration stored by ContentFlow. Google Desktop OAuth uses the system browser, loopback callback, and PKCE. [Google desktop OAuth guide](https://developers.google.com/identity/protocols/oauth2/native-app)
4. Paste a worksheet URL and choose **Validate and discover worksheets**. A public CSV export with a gid can be imported directly. For protected workbooks, use the saved grant to discover tabs, choose **Reels FBE** for the FBE workbook, and import. Quick Start selects the first worksheet you imported. **Test Sheets connection** checks the grant with Google. Worksheet discovery also checks spreadsheet permissions.
5. For the legacy dedicated browser only, enable **Advanced Tools** in step 3 and choose **Switch Google Account**. Sheets consent is unnecessary. Use one Google account per profile. **Verify connection** and **Test Notebook connection** check the dedicated profile, visible account email, homepage controls and service restrictions. Use **Open Gemini Notebook** to sign in or out manually. The Google account may match your Sheets account or be a different account authorized for the project.
6. Preview the selected records and check which Notebook profile will run them. Approve the client data for that account before starting. A saved job can resume only under its original browser profile. Sequence 07 remains blocked and is excluded from new Quick Start batches.

ContentFlow stores Sheets credentials and tokens under `data/google-oauth.dpapi`, encrypted for the current Windows user. **Disconnect Sheets** clears the local Sheets grant and requests revocation. The existing Chrome profile stays at `browser_profiles/contentflow`. Added profiles each have their own protected local Chrome directory and are selected explicitly. No job automatically moves to another profile.

Google imports accept up to ten selected worksheets per request and use the existing row, column and cell bounds. The app shows allocated Google grid rows separately from the physical rows in the imported range, populated records after the selected data-start row, and blank rows. Workflow validation supplies valid, invalid, and excluded counts. Local CSV, TSV and XLSX uploads and workflow editing are available in demo mode.

See the [0.3 acceptance report](docs/V0.3-ACCEPTANCE.md) for verification and remaining live checks.
