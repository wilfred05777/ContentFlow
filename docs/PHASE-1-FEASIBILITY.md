# Phase 1 browser feasibility

## Environment and results

| Item | Verified result |
| --- | --- |
| Python | 3.14.7 at `C:\Python314\python.exe` |
| pip | 26.3 in the base environment and 26.2.1 in `.venv` |
| Git | 2.56.0.windows.4. ContentFlow has no Git repository. Ignore rules were verified in a disposable Git repository. |
| Google Chrome | 158.0.8127.109. Playwright launched the installed browser in both headed and headless modes. |
| Playwright | 1.66.0 in `.venv`. Absent from the base environment before setup. |
| pytest | 9.2.0 in both the base environment and `.venv`. |
| Codex service | Running background daemon 0.166.0. Separate npm CLI 0.176.0 and VS Code binary 0.177.0-alpha.2.1. The versions differ. The version probes emitted a PATH-alias/home-directory warning. The separate launch-time version warning was not reproduced by those probes. The service was left running unchanged. |

Only Playwright and pytest were requested from pip. Their required dependencies were colorama 0.4.6, greenlet 3.5.6, iniconfig 2.3.1, packaging 26.4, pluggy 1.7.0 and Pygments 2.21.0. Pip's dependency check passed. No separate browser binaries were installed.

Run the commands in the [README](../README.md). The verified pytest run used `--basetemp .pytest_cache/phase1-verified` to avoid the managed Windows temp-directory restriction. All 32 tests passed, including prompt preservation, validation, filename characters and device names, configuration, Git exclusions, a mocked manual sign-in transition, and semantic sign-in/Create notebook/ambiguity detection in real Chrome using an intercepted mock document.

## Live observation and approval

Headed Chrome launched with the dedicated profile. Navigation to `https://notebook.google.com/` returned `net::ERR_NETWORK_ACCESS_DENIED`. An independent HTTPS request from the same managed shell could not connect. Live sign-in and locator reliability remain unverified. The local browser test establishes that Playwright can observe accessible controls. English labels are candidates and require confirmation on the real page. The filename helper sanitizes a component. Final path length, collisions and download validation belong to later phases.

Run the observation-only probe from a local session that can reach Google and perform manual sign-in if prompted. Once the real Create notebook control is confirmed, the proposed approval is for one notebook and one import of the public FBE sequence 02 article through the visible Web source interface. The subsequent check would record its URL, verify the source, apply the numbered title and inspect the Short/custom topic controls. The fixture prompt stays local. Check applicable account and Workspace restrictions, and service instructions before acting. Stop on restrictions or quota signals. Google prohibits bypassing protective measures and automated access contrary to machine-readable instructions. Applicable live-site directives could not be confirmed from this environment. [Google Terms of Service](https://policies.google.com/terms) · [Gemini Notebook availability](https://support.google.com/gemininotebook/answer/16164461)

No notebook, source import, video, client file transfer, or spreadsheet action was performed.

## Phase 1B connectivity diagnostics

The managed Windows shell resolved `notebook.google.com` to IPv4 and IPv6 addresses. Direct HTTPS HEAD requests with curl failed to connect on port 443 for NotebookLM, Google Search, and PyPI. Windows network-profile inspection returned access denied. Chrome 158.0.8127.109 launched with the existing dedicated persistent profile, then Playwright raised `playwright._impl._errors.Error` with `Page.goto: net::ERR_NETWORK_ACCESS_DENIED at https://notebook.google.com/`. The probe exited 1 with `navigation_error`. This occurred during navigation, before authentication or locator evaluation. The 30-second navigation timeout did not fire. The results show an outbound connection failure in the managed session. The exact enforcing layer and reproducibility in a normal Windows terminal remain unverified.

The probe uses the installed `chrome` channel in headed mode, disables download acceptance, waits for DOMContentLoaded, and closes the persistent context at exit. The regression run passed all 32 tests and `pip check` passed. No application or dependency changes were needed.

Wilfred verified native Windows connectivity. `Resolve-DnsName notebook.google.com` returned IPv4 and IPv6 addresses, `Test-NetConnection notebook.google.com -Port 443` returned `TcpTestSucceeded: True`, and `curl.exe -I -L --max-time 30 https://notebook.google.com/` returned `HTTP/1.1 200 OK`. The managed-session failure appears environment-specific. The exact cause and native Playwright sign-in and locator behavior remain unverified.

Run the observation-only probe from a normal Windows PowerShell terminal. Calling the venv interpreter directly requires no activation.

```powershell
Set-Location 'C:\AI-Development\ContentFlow'
New-Item -ItemType Directory -Force logs | Out-Null
.\.venv\Scripts\python.exe main.py --sign-in-seconds 180 2>&1 |
    Tee-Object -FilePath .\logs\phase-1b-connectivity.log
$probeExit = $LASTEXITCODE
"Probe exit code: $probeExit"
```

The probe normally logs to the console. The command above also saves sanitized output in the ignored `logs/phase-1b-connectivity.log`. If prompted, sign in manually in the dedicated window and return to the notebook home screen in the same tab. Keep password saving and Chrome sync disabled for this profile. A single visible semantic match prints `Create notebook locator matches role=... count=1` and `Probe outcome=ready` with exit code 0. A connection failure prints `navigation_error`. Uncompleted sign-in or an unrecognized or ambiguous interface prints `sign_in_timeout`, `interface_timeout` or `ambiguous` with exit code 1. Leave the Create notebook control untouched and share only the diagnostic output.

## Phase 1B remediation

The owner verified native DNS, TCP 443, HTTPS, Playwright Chrome launch, live Gemini Notebook navigation, and the signed-in homepage showing existing notebooks. Google displayed “You have reached the maximum number of notebooks.” The Create notebook locator remains unverified live.

The probe checks visible capacity text before looking for Create notebook and reports `NOTEBOOK_LIMIT_REACHED` even when the control is absent. It also detects candidate explicit English video quota messages, distinguishes a recognized authenticated homepage without a matching Create control, and retains distinct sign-in, navigation, timeout and closure outcomes. The quota and homepage locator patterns have mock coverage and still need live confirmation.

Playwright previously supplied `--no-sandbox` by default. The probe now passes `chromium_sandbox=True` with no unsandboxed retry. A headed smoke test using a disposable profile in the managed session confirmed the launch command omitted the flag, but Playwright reported `BrowserType.launch_persistent_context: Timeout 8000ms exceeded.` Chrome logged repeated GPU exits with code `-1073741790` and `GPU process isn't usable. Goodbye.` Native secure launch and authenticated-session reuse remain untested. The dedicated profile was preserved.

Python logging previously sent INFO to stderr, which Windows PowerShell 5.1 can render as `NativeCommandError` when merging streams. INFO and WARNING now use stdout, and ERROR uses stderr. Exit codes still signal outcomes. The updated suite passed all 42 tests and pip reported consistent dependencies. Use the native PowerShell command above for the next observation. A detected account limit prints `Probe outcome=NOTEBOOK_LIMIT_REACHED` and exits 1 without clicking or submitting anything.

## Phase 1D existing-video implementation

The observation probe also recognizes the exact artifact title as an accessible button name. It reports `Reference video opener matches=1 enabled=True` and `video_ready` only after verifying the unique enabled opener. A recognized title with a missing, disabled, or ambiguous opener reports `video_opener_unverified`. A different ready video reports `reference_video_unverified`. These checks do not click the opener or print a page snapshot.

The owner verified that notebook **01 - FBE** contains the completed Short video **01-FBE- How Sales Funnels Book Local Service Clients** (1:19) below the Studio generation controls. Observation matches the artifact by its visible title. Approved download mode opens only a uniquely matched control for that exact title, verifies a matching player panel, and scopes Download to that player. The **Video Overview** generation tile is outside this click path. The exact live accessibility roles remain unverified. The local output filename is `01-FBE-How Sales Funnels Book Local Service Clients.mp4`, with a single prefix.

The CLI targets only the existing FBE sequence 01 notebook at `https://notebook.google.com/notebook/2070a6fd-9e9e-4629-86b0-c1dcdfc8c4cc`. Observation mode reuses secure Chrome and the dedicated profile, reports recognized video status and title, and does not click controls. The separately approved download mode uses the visible download action on a uniquely identified video, with a scoped options-menu fallback. Missing or ambiguous markup stops the operation. The implemented English locator patterns are candidates checked with mocks. Native secure Chrome startup, stored-session reuse, and the actual video and download controls remain unverified.

The downloader creates the local folder only when it has a candidate video to save, holds an exclusive per-filename marker, and stages the transfer before checking the MP4 container for complete `ftyp`, `moov`, and nonempty `mdat` boxes. The check validates container structure rather than playback. Publication uses a hard link within the same output directory, which requires filesystem support and refuses to overwrite. An existing valid file at the same numbered path is treated as already present by filename. A conflicting invalid file is preserved. A process crash can leave a lock marker that requires inspection before retry. No live download was performed. Use the commands in the [README](../README.md#phase-1d-existing-video-probe).

## Phase 1D live download acceptance

On December 12, 2026 at 05:52 Manila time, Wilfred ran the approved native Windows download against the existing **01 - FBE** notebook. The local stage report recorded secure Chrome launch, artifact recognition, title extraction, a unique enabled options control, menu association through `aria-controls`, a verified Download action, a Playwright download event, successful transfer, MP4 validation, and SQLite registration.

| Item | Verified result |
| --- | --- |
| Probe outcome | `video_downloaded` |
| Download strategy | `artifact_menu`, fallback `false` |
| Saved file | `output/FBE/01-FBE-How Sales Funnels Book Local Service Clients.mp4` |
| File size | 5,489,155 bytes |
| SQLite job | 1 in `data/contentflow.db`, sequence 01 |

The menu trace showed six `[unrecognized label]` entries. That marker is intentional privacy sanitization for strings outside the allowlist. The report derives labels from DOM attributes and text, while the actual click requires an exact Playwright accessible-name match on a visible, enabled menu item. The live report shows a successful match but does not retain the underlying label strings, so the reason all six were redacted is unconfirmed. Treat this as a reporting limitation. The working locator was preserved.

This checkpoint verifies a download of an existing artifact and MP4 container validation. Full playback, new generation, and live batch capacity were outside this acceptance run.

The checkpoint review found job 1 marked completed and validated. The saved file's filesystem size matched the stored byte count. Managed Python and PowerShell could read the file metadata but were denied access to the MP4 bytes. The Downloads endpoint validates the file on disk before listing or serving it, so the managed dashboard could not verify this entry. To check it from native Windows without another download, run `.\START_CONTENTFLOW.bat --live` and select **Funnel Builders Expert → Downloads**.

All 97 regression tests passed. The project directory had no Git repository at this checkpoint. A disposable repository confirmed that the existing ignore rules exclude the output MP4, browser profile, SQLite database, client data under `data/`, diagnostic logs, and sample credential files. Keep client input files under the ignored data directory. For a source baseline, initialize a local repository, review the staged source and documentation explicitly, and commit only those files before starting the separately scoped enhancements.

## Phase 1 file inventory

| File | Purpose |
| --- | --- |
| `main.py`, `log_setup.py` | CLI entry point and privacy-conscious console logging |
| `browser_worker.py`, `config.py` | Async Chrome probe, dedicated profile and bounded waits |
| `records.py` | Record validation, sequence formatting and Windows filename sanitation |
| `requirements.txt` | Pinned direct dependencies |
| `tests/test_foundation.py`, `tests/fixtures/fbe-02.json` | Offline tests and the owner-supplied reference record |
