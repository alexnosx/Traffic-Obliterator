# Review: check the router's identity before sending the API key

**Reviewer, start here**
1. Pull first. Read this file, then the code.
2. Continue from "Not checked yet" and the open findings. If the code changed since the last review, check the changes too. A pass covers only the version it names.
3. Add your review below under your own name. Number new findings after the last one.
4. Commit and push only this file, after each part you finish. Have no other unpushed commits. If the push is refused, pull and try again. Never force.
5. Do not change the code. No client data in this file.

Version to review: 70b44c2, compared with 6849c9d on main. Changes since the last review: `git diff 2c972d4 70b44c2`
Built: `netdash/trust.py` pins the certificate the user confirmed, per address, in `data/trusted_routers.json`. The check runs in `connect()` of every new connection, before the first byte of the request. The dashboard, the connection test and the command line sync call `ensure_trusted()` at the start, which asks once.
Decided by Alex: the steps the user sees (2026-12-28, PLAN.md D5). One question per computer, answered with yes. Another device stops the start, or the sync on an open dashboard, with one message. Only the connection test accepts a new router, with the words "trust new router". Without a terminal nothing is asked and nothing is sent. `verify_tls: true` keeps the normal check.
Tested: 175 tests, 19 of them new, pass on Windows (3.11, 3.13) and Linux (3.14). The new ones use real TLS and count the bytes the other end receives. Against the real router with a temporary data folder: refused before the confirmation, asked once, then read devices and passed the connection test. The page was checked in a browser with a replaced router. The question was answered in a real terminal on Linux only, not in the Windows launcher window.
Please check: the fixes for findings 1 and 2, in `netdash/web/server.py`, `netdash/adapters/base.py` and `ChangedDuringTheRunTest`. `WrongRouter` is no longer a `RouterError`, so nothing that tolerates router errors can swallow it.
Known and accepted: the first confirmation relies on the user being at home. The approved mockup also showed the certificate's name; it was left out, because Python has no public way to read it from an unverified certificate, and an impostor can set any name.

## Reviews

### Codex review of 2c972d4

**Result:** Two findings. The local certificate check withheld the key in the tested cases. The two failures are in how the entry points handle a mismatch.

1. **Medium. A mismatch during the first dashboard sync still opens the dashboard.** `netdash/web/server.py:231-238`. If the connection changes after the startup check at line 213, `collector.sync()` returns a `router` failure. The launcher prints it, opens the browser and serves the page anyway. D5 in `PLAN.md` and the agreed startup behavior above say another device stops startup. Check the first sync's result before opening the browser. On a `router` failure, show the existing message, release the server and database, and return a failure. This only changes startup. A sync from an open page still shows the error there. After reconnecting at home, a new launch can retry normally. Any source already committed from the trusted router stays saved.
   Status: fixed in 70b44c2. The launcher closes the server and the database and stops with the message. Tested with a router that is replaced after the first request.
2. **Medium. The connection test can report success after it detects a router mismatch.** `netdash/adapters/unifi.py:350-355`. If the router changes during the optional app-name lookup at the end of the test, `except RouterError` catches `WrongRouter` too. The test saves a report and exits successfully without telling the user that it stopped receiving data from the trusted router. D5 requires the run to stop on a mismatch. Let `WrongRouter` reach the existing stop path in `netdash/probe.py:18-21`. Keep the fallback for other optional lookup errors. The last saved report is preserved on a mismatch, and rerunning the test on the home network checks the router again.
   Status: fixed in 70b44c2, at the cause: `WrongRouter` is no longer a `RouterError`. The test covers a mismatch in the last lookup and checks that no report is saved.

**OpenWrt.** The certificate checks are independent. UniFi reads its stored certificate fingerprint, while OpenWrt validates each new HTTPS connection using `cert_sha256` or normal certificate verification. Keep both when integrating. The merge preview against `70b76c7` found conflicts in `PLAN.md`, `README.md`, `netdash/collector.py` and `netdash/web/static/app.js`. Preserve OpenWrt's data readers and the UniFi `WrongRouter` early exit and banner when resolving the shared code. This was a merge preview only.

**Checked locally.** All 172 tests passed on Windows, including the loopback TLS fixtures. Focused checks with synthetic data confirmed both findings and confirmed that a mismatch partway through a source rolls back that source, leaves its last good sync time alone and skips later sources. A retry then succeeded. `node --check netdash/web/static/app.js` passed. I did not repeat the live router, browser or Windows launcher checks.

**Next action.** The builder fixes the two findings and verifies them against a mismatch during each run. Alex retains the merge decision.

### Codex re-review of 70b44c2

**Result:** Findings 1 and 2 are closed. No new findings in the fix diff.

1. The dashboard stops before opening the browser when the first sync detects another device. It closes the server and database and shows the mismatch message. The regression test changes certificates after the first request and confirms the replacement receives no request. Syncs from an open dashboard still use the existing status message.
2. The connection test now stops on a mismatch during its last lookup. A focused check confirmed that it keeps the previous probe report. A normal failure of that optional lookup still allows the test to finish and write a new report.

**Checked locally.** All 175 tests passed on Windows. The run used synthetic fixtures and loopback TLS. Live router, browser and launcher checks were outside this re-review.

**Next action.** Alex can decide whether to merge the reviewed branch.
