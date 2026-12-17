# Chrome Companion and Notebook accounts

## 0.4.0

Reload Companion 0.4.0 in the intended Chrome profile. Pair from the dashboard in that same window. Reopening the same dashboard tab can reuse its verification tab. A new session never inherits a Start grant. Switch Google Account directs you to the current workspace or the dedicated profile picker. To change Chrome profiles, open and pair the dashboard in the intended Chrome window. Verify the observed Notebook email before approving. A stale or verification-only adapter cannot authorize execution.

A generation hold follows the verified email. Check provider availability before clearing it in Google Accounts. Reconnect and verify after an authentication failure. A capacity restriction needs separate resolution. Never rotate accounts to work around limits.

## Pair an existing Chrome workspace

The v0.3.6 execution update requires Companion version 0.3.6.1 and a restarted backend. Account verification alone never starts work. Local records and history stay available. Your Chrome profile email and the active Notebook account can differ.

1. Wait for existing batches to stop. Stop the old dashboard with Ctrl+C in its console. Start the updated backend under the Windows account that owns the data.

~~~powershell
Set-Location 'C:\AI-Development\ContentFlow'
.\.venv\Scripts\python.exe .\dashboard.py --live
~~~

2. In the intended Chrome workspace open chrome://extensions. For an installed copy click **Reload**, check the version and accept the downloads permission if authorized. For first installation enable Developer mode and select **Load unpacked**. Choose C:\AI-Development\ContentFlow\chrome_extension, the directory containing manifest.json. Follow organizational installation policy. Keep the manifest key intact. Chrome should show extension ID hhdgaahdkodkmcldgdbimhdejicmdmff.
3. Open or reload http://127.0.0.1:8765/ in that profile. The exact address matters. The localhost alias, other ports and incognito windows are excluded. In Chrome's Extensions menu click **ContentFlow Chrome Companion** with the dashboard active. This authorizes this profile to share its identity and Notebook observations with the local dashboard. Repeat in each authorized Chrome profile separately.
4. In Quick Start step 3 check the detected Chrome email. Choose **Verify current workspace**. The Companion opens a Notebook tab in this window or checks its existing tab. **Open Gemini Notebook** brings that tab forward. Complete any Google sign-in or MFA there. The extension cannot inspect the Google sign-in page. Return to the Notebook homepage, then the dashboard. Allow several seconds for the next observation.
5. Compare both emails. Verification requires a signed-in Chrome profile, one unambiguous visible Google Account control and authenticated Notebook homepage controls. If they differ, use Google's account menu in that tab to select the authorized account. Missing or localized controls can leave the result unverified. Respect capacity and quota messages. Never rotate accounts to evade restrictions.
6. **Reconnect browser** reloads this dashboard with a new connection and clears transient selections. After extension updates use Reload in chrome://extensions and reload the dashboard. Disable or remove the extension in that Chrome profile to stop sharing. Existing Notebook tabs are left open.

## Permissions and boundaries

The Manifest V3 extension uses identity and identity.email for [Chrome profile information](https://developer.chrome.com/docs/extensions/reference/api/identity), storage for a random installation ID and short-lived per-tab tokens, and scripting for fixed [isolated Notebook actions](https://developer.chrome.com/docs/extensions/reference/api/scripting). It uses [tabs](https://developer.chrome.com/docs/extensions/reference/api/tabs) without broad tabs permission, and [runtime messages](https://developer.chrome.com/docs/extensions/reference/api/runtime) restricted to the extension's own top-level dashboard script. Chrome host patterns cover HTTP 127.0.0.1 and HTTPS notebook.google.com and notebooklm.google.com. Code further checks the dashboard port and root URL. The [downloads permission](https://developer.chrome.com/docs/extensions/reference/api/downloads) allows Chrome download events and transfer checks. The listener acts only on an MP4 associated with a pending notebook path and searches only its matching download ID. No cookie, password, Google OAuth token, debugging or arbitrary scripting interface is requested.

The dashboard issues a random page challenge. The backend accepts observations on one loopback endpoint from the expected extension origin and binds the first report to the installation ID and a private bearer token. Later reports require the same token and ID. A missing heartbeat clears the displayed verification after 25 seconds. Idle sessions expire after ten minutes. A reload creates a fresh session. Pairing is local to the Chrome profile. Protect the local Windows account and extension source. The connection is designed for a trusted localhost host, not a hostile local process.

## Single-video acceptance

1. Confirm the intended Chrome profile and Notebook email match and the Companion has the current execution adapter. Check that Chrome saves to the Windows Downloads folder and that the configured project location is writable. Keep both the dashboard and the verification homepage open.
2. With organizational permission and explicit authorization for one live generation, select the correct project and worksheet. Verify the prefix and output folder. Set batch size and concurrency to 1. Preview **after** verification. Clear any previous selection across pages, then select exactly one pending record with no prior submission. Inspect the source URL and exact prompt.
3. Review the actual email, sequence, one-record count, project, source, destination and expected filename in step 8. Confirm shared-source ownership if prompted. Check the approval box and press **Start Batch** once. This is the step that can consume an allowance.
4. Follow Jobs and Production. The extension creates a separate job tab in the same window. Leave it open. Check for the source, Short format, generation, video readiness and download. Confirm Downloads shows a validated numbered MP4 with the correct project prefix, nonzero size and the expected notebook link. For multiple groups, Quick Start runs only the first. Approve remaining groups separately in Jobs using the original workspace.
5. If blocked, inspect the existing notebook and the job checkpoint before another action. A creation or submission intent is not proof of failure. Do not resubmit to resolve an ambiguous outcome. If a generation or capacity warning appears, wait for provider availability on that account. Never rotate accounts to avoid limits.

The extension accepts a genuine Start click in the paired dashboard and fixed operations for that batch. The backend checks the bound installation, connection revision, verified email, selected record identities, project settings and source revisions. Each job uses its own tab and rechecks the account. Changing account or losing the connection invalidates the preview. A fresh approval in Jobs may resume only a matching installation and account. Workspace jobs never start the dedicated Playwright worker.

Chrome stages downloads with a random filename in **Downloads/ContentFlow**. The listener requires the exact notebook path as the download referrer. If Chrome omits the referrer, saves elsewhere or changes the filename, inspect Downloads manually. Do not generate again. The backend checks the MP4 structure, copies to a temporary file in the project folder, validates again, publishes without overwriting and records completion. The original staging copy is retained.

## Troubleshooting

- **Adapter unavailable** means an old extension or backend is still loaded. Stop the previous backend, restart it, reload the extension and hard-refresh the dashboard. Confirm downloads permission.
- **Identity unavailable or mismatched** means Chrome or the visible Notebook account could not be verified. Resolve sign-in in the assigned workspace and preview again.
- **Control unavailable** means the expected English Notebook controls were missing or ambiguous. Inspect the job tab. The adapter will not guess a menu position or submit another generation.
- **Disconnected** means the heartbeat or assigned tab was lost. Check Jobs and the notebook first, then reconnect. Do not reload during a running batch.

## Connect a dedicated Notebook account

1. Start the live dashboard using the Windows account that owns ContentFlow. Select the intended project and review its spreadsheet and worksheet. Saved files work without Sheets authorization.
2. Under **3. Select Notebook account**, expand **Advanced Tools**, opt into the dedicated browser for this tab and click **Switch Google Account**. Choose a saved session or **Add another account** and enter a label. The label is only a local name.
3. Choose **Open and verify**. Complete any Google sign-in and MFA in the dedicated Chrome window. Leave it open until ContentFlow verifies the email and closes it. Use **Open Gemini Notebook** for a manual visit, then close that window before rechecking. Keep the original work profile intact. Do not change it into a personal profile.
4. To recheck, select **Verify connection**. **Test Notebook connection** runs the same read-only check. A single visible Google account control must identify one email on an authenticated Notebook homepage. Confirm the exact address and last successful verification time. A missing or ambiguous email, changed identity, sign-in challenge, unavailable directory, capacity warning or quota warning prevents execution. If the account has changed, restore the original account in that profile or add a separate profile for independently authorized work.
5. After verifying, preview the records again. Review the project, saved source, worksheet, sequences, account email, batch size, concurrency, filename and destination in step 8. If the same data is stored under another project, confirm the intended owner separately. If it belongs elsewhere, switch projects and select its existing copy or upload the original file there. No job is transferred.
6. Only approve live work after the organization authorizes the exact records for that account. A personal email or a successful test cannot establish that permission. The worker rechecks the active session and visible account before operations. Wait for a running batch to finish before changing profiles.

The dashboard's Chrome workspace, the optional Sheets grant and each Notebook profile are independent. The selected profile and last verified identity persist in local SQLite settings. The approved email also appears in local execution snapshots and audit events. Protect the database and backups as private data. Chrome sessions stay inside the dedicated browser_profiles directory. Each browser launch uses the selected directory with Chrome sandboxing enabled.

**Disconnect profile** disables execution and invalidates verification. Reconnect, then verify again. Google sign-in remains on disk until you sign out manually. Profiles cannot be silently rebound to a different verified email. Historical attempts without a profile event retain the original profile. Old plans without recorded emails cannot prove which Google account was used. Do not retry an inconsistent or restricted plan.

## Read account activity

Production shows application observations across projects. Pick a UTC date for daily activity or clear it for history. Active jobs are current. A successful check records the time and state, without storing Google credentials or an email in the check history. Counts cover observed creations, confirmed submissions, ready artifacts, downloads, failures and restriction events. Repeated observations can represent the same restriction. Older attempts may lack explicit confirmation events.

A capacity or quota message pauses affected work. Review blocked jobs and pending groups. Resume only with permission on the original profile after the restriction clears. Never assume a midnight reset. Account totals cannot establish provider-wide usage or remaining capacity.

## Optional Sheets provider

Use **Optional Google Sheets settings** only for remote spreadsheets. **Switch Sheets account** requests Sheets OAuth consent. A 403 there leaves saved records and Notebook verification available. Cancel a pending Sheets prompt if Google did not redirect back. Validate the URL explicitly. A public worksheet can use anonymous CSV access. Private reads use the existing Windows-encrypted grant with automatic token refresh when allowed. Reconnect only if needed. Developer client setup stays inside Advanced Settings. Switching or disconnecting Sheets affects future protected reads. It leaves Chrome sessions and saved data intact.

