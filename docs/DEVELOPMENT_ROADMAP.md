# ContentFlow development roadmap

Each phase requires explicit owner approval. Account limits or missing UI capabilities can block progression. Record actual service behavior and resume only within verified limits.

The Phase 1D acceptance checkpoint passed on December 12, 2026. Native Windows downloaded the existing FBE 01 Short via the artifact menu with no fallback, validated the 5,489,155-byte MP4, and persisted SQLite job 1. This establishes the baseline for downloading an existing artifact. Live creation, source import, generation, and batch capacity remain separate checks. [Phase 1 acceptance record](PHASE-1-FEASIBILITY.md#phase-1d-live-download-acceptance).

| Phase | Scope | Acceptance criteria |
| --- | --- | --- |
| 0 | Discovery and documentation | Inspect the workspace and report Python executables, pip, Git, Playwright and Chrome. Verify the five documentation and ignore files. Confirm no external workflow was exercised. |
| 1 | Single-notebook browser feasibility | Verify Python and Playwright compatibility, launch dedicated Chrome, allow manual sign-in and observe the Create notebook control. Report access results before asking the owner to approve any live creation or import. After that approval, create at most one notebook, capture its unique URL, import and verify the intended article through Web, verify the numbered title, and inspect Short and the custom topic field without generation. |
| 2 | Single-video generation and download | Submit the exact fixture prompt once in Short format. Track readiness, retrieve the generated title, save one validated MP4 at the numbered path, demonstrate collision handling, and persist the notebook URL, status, and output path. |
| 3 | Three simultaneous jobs | Run three distinct records in three tabs. Verify record-to-notebook and record-to-file mapping, independent download as each becomes ready, and no overlap with an unapproved next batch. |
| 4 | Five simultaneous jobs | Run five distinct records with verified mapping. Demonstrate per-job timeout or failure isolation and preserve a result for all five jobs. |
| 5 | Ten simultaneous jobs | Run ten distinct records only if account limits permit. Verify independent records and downloads. Exercise pause handling for quota, authentication, and account restrictions through controlled tests. A quota-limited live run does not establish ten-job support. |
| 6 | Spreadsheet integration | With authorized access, read Reels FBE and compare the B/C/D tuples to expected fixtures. Verify blank separator handling, exact multiline prompts, missing-field reporting, and CSV/manual fallback. Keep E–G out of write scope unless separately approved. |
| 7 | Persistent queue and recovery | Inject interruptions around notebook creation, submission, readiness, and download. Verify resumption with the existing notebook where known, reconciliation of ambiguous state, no duplicate automatic submission, and no silent file overwrite. |
| 8 | Local dashboard | Demonstrate input selection, batch size selection, job status and errors, and pause/resume from a local interface against the same persisted queue. |
| 9 | Regression and documentation | Run the local test suite and authorized end-to-end checks. Document setup, login, configuration, recovery, and verified capacity. Record remaining limitations. |

Persist notebook identifiers and job checkpoints from the first approved live steps. Phase 7 expands those checkpoints into a restartable queue.

## Feasibility risks

- Playwright runs against the installed Chrome build. Native Windows verified navigation and the FBE 01 artifact-menu download. Managed execution previously encountered secure browser startup or network restrictions. [Phase 1 findings](PHASE-1-FEASIBILITY.md).
- Source import, Short generation controls, other artifact layouts, and account limits remain live feasibility checks. A blocked or unverifiable source must prevent generation for that job.
- Remote submission can succeed before the browser reports it. Recovery must examine the existing notebook before retrying.
- Distinct generated titles can sanitize to the same filename. A download can also be incomplete or invalid. Reserve unique names and validate before publishing.
- Live spreadsheet permissions and API access are unverified. Keep local fixtures available for testing and defer Google authorization to the approved phase.

## Product versions

| Version | Status |
| --- | --- |
| 0.1 | Native FBE 01 existing-video download verified. A code checkpoint and database backups are stored locally under `data/`. Playback remains a separate acceptance check. |
| 0.2 | Local workbooks, Data Explorer, workflow configuration and versioning, audit reports, and approved snapshots for the existing job queue. |
| 0.2.1 | Desktop OAuth and read-only Sheets imports shared across Projects and Data Sources. Mocked API acceptance and local regressions are complete. Native browser visual acceptance and an authorized Google account check remain open. |
| 0.2.2 | Quick Start restores one-page video automation and hands validated records to the existing queue. Local simulations cover both operation modes and independent concurrency. [Acceptance report](V0.2.2-ACCEPTANCE.md) |
| 0.3 | Unified Google Connections in Quick Start, reusable developer OAuth configuration and distinct Gemini Notebook Chrome profiles. Local and mocked tests cover cancellation, account switching, capacity detection and job-to-profile binding. Native connection acceptance is tracked in the [0.3 report](V0.3-ACCEPTANCE.md). |
| 0.3.1 | Interactive Record Manager, responsive navigation, job and download cards, local row edits and conflict-aware Sheets refresh. Grouped approvals reuse the existing batch manager. Demo acceptance passed in sandboxed Chrome across 320–1920 px. Physical Android and authorized live checks remain separate. [Acceptance report](V0.3.1-ACCEPTANCE.md). |
| 0.3.2 | Blank Notebook URL registration fixed. Approved jobs and the first batch register atomically. The header shows each project's batch history. All four requested batch and concurrency plans verified with a synthetic workbook and mock browser. [Acceptance report](V0.3.2-ACCEPTANCE.md). |
| 0.3.3 | Persistent worksheet identities, independent Notebook profiles, observed activity, production filters and CSV export. [Local acceptance and live checks](V0.3.3-ACCEPTANCE.md). |
| 0.3.4 | Dedicated Notebook email verification and execution binding, project destination checks, shared source review and exact selection confirmation. [Investigation and acceptance](V0.3.4-ACCEPTANCE.md). |

The owner reported successful live Sheets consent, 13 discovered worksheets, Reels FBE import, and existing-video download. Next, verify the v0.3 connections in native Windows with the existing Sheets grant and each separately authorized Notebook profile. Confirm that the work account capacity warning leaves sequence 07 blocked. New live creation and generation require separate approval before one Short from source import through playback. Progress through approved sizes of 3, 5 and 10 and record actual permitted concurrency.

Read-only verification found Job 1 completed and matched its stored size to the existing file. The file passed container validation through the authorized Windows command runner. Verify playback and the validated listing under the owner's Windows account.
