# Review: check the router's identity before sending the API key

**Reviewer, start here**
1. Pull first. Read this file, then the code.
2. Continue from "Not checked yet" and the open findings. If the code changed since the last review, check the changes too. A pass covers only the version it names.
3. Add your review below under your own name. Number new findings after the last one.
4. Commit and push only this file, after each part you finish. Have no other unpushed commits. If the push is refused, pull and try again. Never force.
5. Do not change the code. No client data in this file.

Version to review: 2c972d4, compared with 6849c9d on main
Built: `netdash/trust.py` pins the certificate the user confirmed, per address, in `data/trusted_routers.json`. The check runs in `connect()` of every new connection, before the first byte of the request. The dashboard, the connection test and the command line sync call `ensure_trusted()` at the start, which asks once.
Decided by Alex: the steps the user sees (2026-12-28, PLAN.md D5). One question per computer, answered with yes. Another device stops the start, or the sync on an open dashboard, with one message. Only the connection test accepts a new router, with the words "trust new router". Without a terminal nothing is asked and nothing is sent. `verify_tls: true` keeps the normal check.
Tested: 172 tests, 16 of them new, pass on Windows (3.11, 3.13) and Linux (3.14). The new ones use real TLS and count the bytes the other end receives. Against the real router with a temporary data folder: refused before the confirmation, asked once, then read devices and passed the connection test. The page was checked in a browser with a replaced router. The question was answered in a real terminal on Linux only, not in the Windows launcher window.
Please check: any path that can send a request without the check; what happens when the connection drops or the network changes during a sync; whether the texts are clear to someone who is not technical.
Known and accepted: the first confirmation relies on the user being at home. The approved mockup also showed the certificate's name; it was left out, because Python has no public way to read it from an unverified certificate, and an impostor can set any name.

## Reviews
