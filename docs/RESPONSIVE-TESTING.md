# Responsive browser verification

## 0.4.0 regression checks

Use a fresh temporary directory for each run. The browser tests use installed Chrome, disposable profiles, local HTTP fixtures and synthetic identities.

~~~powershell
Set-Location 'C:\AI-Development\ContentFlow'
$env:CONTENTFLOW_TEST_CHROME='1'
.\.venv\Scripts\python.exe -m pytest tests -q -p no:cacheprovider
node --test tests/companion_worker.test.js
~~~

At mobile width check the account switch, overflow, preserved pre-verification selection, approval reset, source confirmation and reordered Download menu. At desktop width check the project default after switching and the restored mapping. Physical Android and live provider checks remain separate. See [acceptance](V0.4-ACCEPTANCE.md).

## Windows startup

```powershell
Set-Location 'C:\AI-Development\ContentFlow'
.\.venv\Scripts\python.exe .\dashboard.py --open
```

Use the demo mode for layout and job testing. Open http://127.0.0.1:8765/ if needed. In Chrome, open DevTools with Ctrl+Shift+I and toggle the device toolbar with Ctrl+Shift+M. Set the width and reload on the desktop and mobile layouts at least once.

| Layout | Widths in CSS pixels | Verify |
| --- | --- | --- |
| Android-sized emulation | 320, 360, 375, 390, 412, 480 | No page-level horizontal scroll, drawer and Escape behavior, touch-friendly page controls, full prompt and URLs in cards, and visible disabled explanations |
| Tablet | 768 | Navigation toggle, flexible form grids, readable cards, portrait and landscape |
| Desktop | 1024, 1280, 1440, 1920 | Persistent navigation, data-table scroll containment and headers, focus outlines, pagination and job review |

Select an eligible row, go to another page, select another row and return. Change the viewport without reloading and confirm both presentations retain those selections. Review a registered record and check its job error and available actions. Tab through controls, open and close local edit and video dialogs, and check that both approvals and the active project remain visible. At narrow widths verify that `document.documentElement.scrollWidth <= innerWidth` in DevTools. Verify empty filters, an invalid URL, a long multiline prompt and a blocked job.

## Automated browser and screenshot run

```powershell
Set-Location 'C:\AI-Development\ContentFlow'
$env:CONTENTFLOW_TEST_CHROME = '1'
$env:CONTENTFLOW_SCREENSHOTS = '.pytest_cache\v031-screenshots'
.\.venv\Scripts\python.exe -m pytest -q tests/test_workspace.py -k secure_chrome_dashboard --basetemp .pytest_cache/v031-native-browser
```

The opt-in test uses a temporary Chrome profile, sandboxing and demo fixture data. It checks all eleven widths in the table and a 740 × 360 landscape viewport. It verifies page overflow, selections across pages and viewport changes, the drawer, job review, local validation and reset, and the visible reason for a disabled selection. The follow-up run passed after launching Chrome through the authorized Windows command runner. The demo screenshots captured in this workspace are in `test-results/v031-browser-screenshots/` (desktop Quick Start and Record Manager, mobile Quick Start, navigation, record cards, Jobs and Downloads). The commands above reproduce the test from native Windows under your own interactive account.

## Physical Android and future deployment

DevTools changes viewport dimensions on the Windows host. Physical Android testing also covers device Chrome behavior, touch, rotation and playback. The dashboard binds to `127.0.0.1`, which is the Windows host's loopback address. A phone's loopback address refers to the phone itself.

Local network access requires a separately authorized host or restricted proxy configuration. For secure physical-device testing, keep the worker private and scope access to approved users and devices through an authenticated private network and HTTPS gateway. A deployment design should include per-project authorization, session and request protections, host allowlists, and auditing. Keep OAuth callback, Chrome profiles, Windows-host actions and SQLite behind the host boundary. Avoid publishing the unauthenticated dashboard or changing its existing binding during layout testing.

A future PWA would add installability and an explicit caching and offline policy. A native Android app would require its own client design and deployment. This release changes the browser interface while keeping the worker on Windows.
