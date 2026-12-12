# ContentFlow project requirements

## Input contract

The planned source is [Funnel Builders Experts](https://docs.google.com/spreadsheets/d/161mVhebRmFm-s1Vl9RFcXOoG-Bsg95Ma545Rawh2yh0/edit?usp=sharing), worksheet **Reels FBE**. Sheets API access is unverified. CSV and manually supplied records are the initial fallback.

| Column | Field | Use |
| --- | --- | --- |
| A | BLOG KEYWORD | Optional identification |
| B | BLOG URL | Required article URL |
| C | Sequence number | Required naming identifier |
| D | PROMPT erdo | Required exact video prompt |
| E | VIDEO LINK (erdo) | Future integration |
| F | Gemini Links | Future integration |
| G | VIDEO LOCATION | Future integration |

Skip empty separator rows. Report partial records with missing required fields. Preserve B, C, and D as one record and pass the prompt through verbatim, including line breaks and whitespace.

## Notebook and video workflow

1. Create a notebook at the user-specified NotebookLM entry point, `https://notebook.google.com/`, and capture its unique URL and available identifier. Persist that identity as soon as available.
2. Find **Search the web for new sources**, select **Web**, enter the record's blog URL, and submit. Wait for import and verify that the imported source matches the intended article. Treat unverifiable or mismatched imports as errors.
3. Capture the generated notebook title when available and rename the notebook to `NN-FBE-Generated Notebook Title`. Use column C as the sequence, pad short numeric identifiers to two digits, and preserve longer identifiers.
4. In **Studio**, open **Video Overview**, select **Short**, enter the exact prompt in **Customised topic**, and submit. Treat the UI labels and available formats as feasibility checks.
5. Monitor the job until ready, retrieve the generated video title, and download it under `NN-FBE-Generated Video Title.mp4`. Preserve the actual title where available and sanitize Windows-invalid characters, reserved names, trailing spaces and periods, and path-length issues. Detect collisions and choose a distinct filename or report a conflict.
6. Verify that the file exists, is nonempty, and is a valid MP4 using a format-aware check. Persist the result, final path, and any structured error.

## Batches and recovery

- Support configurable batch sizes of 1, 3, 5, and 10 after the corresponding capability gates. Use one browser page per job and keep its sequence, URL, prompt, notebook URL, generation status, download status, filename, and errors independent.
- Monitor jobs concurrently where supported and download each video as soon as it is ready. Hold the next batch until every current job has a recorded resolution, unless the operator explicitly configures otherwise. Service and authentication pauses require resolution before additional submissions.
- Stop new submissions when Google reports a quota, authentication challenge, or account restriction. Keep job state for operator intervention. Never bypass controls.
- Treat maximum notebook capacity as a distinct block on new notebook creation. Preserve existing notebooks and their job associations. Treat video generation quota as a separate block on generation. Keep queued jobs paused for the affected operation until the service permits it.
- Resume from persisted state and reuse known notebooks. Record generation intent before submitting and reconcile uncertain outcomes in the same notebook before retrying. When a crash leaves notebook creation itself uncertain, require reconciliation before creating a replacement.
- Use a dedicated browser profile with manual sign-in and Chromium sandboxing enabled. Treat secure browser startup failures as a stop condition. Protect session data and tokens, exclude the profile from Git, and keep credentials and session material out of logs. Use explicit state-based waits, semantic locators, bounded timeouts, and structured errors with job and step context.

## Proposed architecture

| Component | Responsibility |
| --- | --- |
| `main.py`, `config.py` | Local CLI, project settings, allowed concurrency, paths, and timeouts |
| `spreadsheet_reader.py` | CSV and manual record ingestion, with a later Sheets adapter |
| `batch_manager.py` | Async scheduling, per-job ownership, batch boundaries, and pause coordination |
| `browser_worker.py` | Playwright async notebook workflow using a dedicated Chrome context and one page per job |
| `database.py` | SQLite job records, durable checkpoints, and recovery |
| `download_manager.py` | Per-page download handling, Windows naming, validation, and safe publication to `output/FBE/` |
| `tests/` | Pytest coverage using local fixtures and separately authorized live feasibility runs |

Keep logs, runtime data, browser profiles, and videos local. Start with a CLI and add a dashboard later. The module layout is provisional. The proof of concept needs no React, Docker, cloud hosting, paid API, or external database.
