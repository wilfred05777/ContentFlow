# ContentFlow project instructions

Wilfred owns the project and approves phase transitions. ChatGPT coordinates and architects the project. Codex implements the approved scope.

## Authorization

The consolidated MVP directive authorizes local development and mock testing across all MVP components, including project-local dependency installation. Preserve the dedicated browser profile and existing working tools. Notebook creation, source import, live generation, and the reference video download require explicit approval of the specific operation or selected batch. Protected Sheets reads require an authorized OAuth credential. Explicit URL validation may read an anonymously accessible Google CSV export. Development tests must mock both paths. Sheet write-back, notebook deletion, quota circumvention, purchases, subscription changes, and Codex service changes are out of scope. Roadmap descriptions do not grant live authorization.

## Implementation rules for approved phases

- The post-milestone directive authorizes the 0.2 local workspace and mock tests. Keep existing live and demo data separate, back up SQLite before structural changes, and preserve approved execution snapshots. Live external operations still require their applicable authorization.

- Live execution must bind the approved profile ID, observed Google email, project, source records and destination. Verify identity in the dedicated session before external mutations. Never derive it from the dashboard browser, Sheets OAuth or a label. Reject inconsistent legacy plans without modifying their jobs. Project changes and account verification changes invalidate unapproved previews.
- Keep production identities and snapshots project-scoped. Preserve links to jobs across refresh and profile changes. Back up both databases independently before migrating them. Never infer available quota from local activity.
- Work locally and incrementally. Use Python, async Playwright, asyncio, SQLite, and pytest as the baseline. Keep dependencies minimal and test each phase against its acceptance criteria.
- Keep each record's blog URL, sequence, and exact prompt together. Never derive the sequence from a row index. Preserve prompt whitespace and punctuation.
- Preserve original spreadsheet values separately from local edits. Revalidate edits and refresh conflicts before approving job inputs. Keep record pagination, execution group size and concurrency independent.
- Use a dedicated automation browser profile and manual sign-in. Never request or embed passwords. Keep credentials, cookies, tokens, profiles, local records, and generated outputs out of Git.
- Keep Google Sheets OAuth authorization separate from Gemini Notebook Chrome sessions. Reuse the protected developer client and existing grant unless the operator explicitly replaces it.
- Require explicit approval for the selected Notebook account to receive client data. Use a separate dedicated profile per authorized account. Keep each live job bound to its original profile, including older jobs that ran under the original profile. Preserve blocked jobs and stop on quotas or capacity limits without rotating accounts or retrying them automatically.
- Use semantic locators, explicit state-based waits, bounded timeouts, and structured errors. Keep logs free of secrets and avoid logging full prompts by default.
- Pause on service limits, authentication challenges, and account restrictions. Respect applicable Google terms and service controls.
- Persist notebook identity and reconcile ambiguous submissions against the existing notebook before any retry. Validate downloads and prevent silent overwrites.

See [requirements](docs/PROJECT_REQUIREMENTS.md) and the [roadmap](docs/DEVELOPMENT_ROADMAP.md).
