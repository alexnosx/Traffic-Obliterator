# Implementation plan (draft 3, 2026-11-16)

Replaces draft 2. ARCHITECTURE.md explains how the system works and
holds the measurements this plan relies on.

## What changed since draft 2

1. Version one is cut to the simplest thing that works: devices, app
   usage and blocked traffic, read from the router API. The owner's
   rule is simple and robust first.
2. NetFlow is parked. The test shows it works, but it brings an
   always-on listener and about 1.2 million records a day. It gets its
   own plan after version one works.
3. Codex reviewed draft 2 ([CODEX_REVIEW.md](docs/how-it-was-built/CODEX_REVIEW.md)). The table at the end says
   what was taken and what was not.

## The rule for what gets in

A feature or a review finding gets into version one only if, without
it, the page would show wrong data, a run would break, or the key or
the data would leak. Everything else waits.

## Open decisions

| # | Decision | Recommendation | Settled by |
|---|---|---|---|
| D1 | Use a view-only API key | Yes, if it reads the same endpoints. A stolen key could then only read | Owner creates the key, probe is re-run |
| D2 | Roles | Assumed: Claude builds, Codex reviews at each gate, the owner approves each commit | Owner |
| D3 | NetFlow in version one | Decided: off. Switched on by hand when a device needs investigating | Owner, 2026-11-16 |
| D4 | Router's built-in block rules | Decided: routine. Counted, not listed, never flagged. Only rules the owner creates are flagged | Owner, 2026-11-17 |
| D5 | Check the router's identity before sending the key | Decided: the user confirms the router once per computer, and every later connection must show the same certificate. Another device stops the program or the sync and gets nothing. Only the connection test accepts a new router. Replaces sending the key to any device at the configured address. Accepted limits: the first yes relies on the user being at home, and the question does not show the certificate's name, which Python cannot read reliably and an impostor can choose. Codex reviewed it twice; both findings taken (a router that changes during the first sync, or during the last step of the connection test, now stops the run) | Owner, 2026-12-28 |
| D6 | Background collection | Decided: one daily run for the report, started by Windows. Replaces "nothing runs in the background" for whoever installs it | Owner, 2026-12-28 |
| D7 | When the daily report runs | Decided: from 11:00 to 12:00, on the home network only. A day without a run in that hour is skipped | Owner, 2026-12-28 |
| D8 | What the daily report mentions | Decided: the existing flags, for yesterday. Blocks by the owner's rules are listed but never cause a report alone. It arrives as a notification without details, and the page opens on a click | Owner, 2026-12-28 |

## Goal

Version one: double-click a launcher and get a local page that shows
every device on the home network, which applications it used and how
much, what the router blocked, what changed since the page was last
opened, and a short written summary per device.

Destinations (who each device talked to) are not in version one.

## Principles

1. Read-only toward the router. Queries only.
2. Rules detect, the model explains, the owner decides. No model
   output ever triggers an action.
3. Everything stays on the PC. The page is served on 127.0.0.1 only.
4. The core never touches router-specific data. Adapters translate.
5. Each phase ends at a gate. No phase starts until its gate passes.
6. Each phase gets a task-level plan with tests before it is built.

## Phases at a glance

| Phase | Delivers | Build | Calendar wait |
|---|---|---|---|
| 0. Connection test | What the key can read | Done | None |
| 1. Collector and database | History on the PC | Done, gate closed 2026-11-17 | None |
| 2. Dashboard page | The page | Done, gate passed 2026-11-17 | None |
| 3. Report and summaries | Flags, report, summaries | Done, gate passed 2026-11-17 | None |
| 4. Model analysis | Written breakdown of flags | Implemented, offline tests | Owner reviews 10 cases |
| 5. Daily report | A notification and a page about yesterday | Built, installed 2026-12-28 | First real run |
| Later | NetFlow destinations, hostnames, blocking, second router | Each its own plan | |

Version one (Phases 1 to 3) was done on 2026-11-17.

The first sync ran on 2026-11-16 at 23:13 and stored hourly history
back to the router's first hour, 2026-11-10 21:00. Nothing was lost to
the router's 7 day limit on hourly data.

## Phase 0. Connection test (done)

Devices, app usage, app names and blocked flows are readable with the
API key. Allowed flows are not recorded by this router. The probe now
reports that as "Where each device calls: NOT available".

## Phase 1. Collector and database

- Adapter contract changes listed in ARCHITECTURE.md.
- UniFi adapter: `get_devices`, `get_app_usage`, `get_flows` (blocked),
  app name catalog.
- SQLite store with keyed writes.
- Collector with four sync rules:
  1. A run fixes "now" once and uses it as the upper bound of every
     query.
  2. A run reads everything since the last good run, and always at
     least the last 24 hours. Rows are keyed, so reading a row again
     replaces it and never adds one.
  3. Each source is written in one transaction. The "last good sync"
     time moves only when that transaction commits.
  4. App usage is stored at one resolution, hourly. Verified: 24
     hourly queries add up to one 24 hour query, back to the router's
     first day.
- Tests run against a fake adapter and responses shaped like the
  router's, with device names and addresses replaced.
- Run a sync with `python -m netdash.collector`, the tests with
  `python -m unittest discover -s tests -t .`

Gate:
1. A second sync right after the first adds 0 rows.
2. A source that fails midway stores nothing and keeps its last good
   sync time.
3. Device count equals the router UI.
4. For one 24 hour window, per-device traffic is within 5 percent of
   the router's Activity page.
5. Blocked flow count for that window equals the router's own count.

Gate status, 2026-11-16:

| # | Result |
|---|---|
| 1 | Pass. The second sync added 0 devices, 0 usage rows and 1 flow, a new one that arrived between the two runs |
| 2 | Pass, by test. Since the Codex gate review this includes an answer that arrives with the wrong shape |
| 3 | Pass, 2026-11-17. The router UI lists 9: the same 8 online devices, names matching, plus the one offline device seen in the last 24 hours. The UI hides the other 3 offline devices, last seen 4.7 to 6.6 days ago; the database keeps every device since setup, 12 in all |
| 4 | Pass, closed by the owner, 2026-11-17, on the all-device 1W comparison: page 95.6 GB, database plus the hour in progress 92.5 GB, 3.3 percent lower, not explained. The per-device 24 hour check as written cannot be measured: the Activity page's 1D window starts mid-hour and the router counts such a window unevenly (12.3 GB from 14:21, 18.1 GB from 14:00). Stored hours match the router API exactly |
| 5 | Pass. 915 stored, 915 on the router |

Codex gate review ([PHASE_1_GATE_REVIEW.md](docs/how-it-was-built/PHASE_1_GATE_REVIEW.md)), what was taken:

| # | Finding | Taken | How |
|---|---|---|---|
| 1 | An error text can carry the API key | Yes | The key is removed from every error text before it is returned, printed or saved. Raw router messages are kept, they are needed to diagnose a failure |
| 2 | A wrong-shaped answer passes as an empty one | Yes | Every answer must carry its expected list, and a flow page must say whether more follow. Otherwise the source fails and stores nothing |
| 3 | A re-read cannot remove rows the router withdrew | No, for now | Measured: 8,557 stored rows re-read 11 minutes later, 0 changed, 0 withdrawn. Deleting on re-read would erase good history if the router thins hours older than 7 days. To be measured again after 2026-11-17 21:00, when the first hours pass 7 days |

## Phase 2. Dashboard page

- A launcher that starts the local server, syncs, and opens the
  browser. A second double-click finds the server running and only
  opens the browser. Closing the launcher window stops the server.
- Views: overview, devices, one device (apps, timeline, blocked
  traffic), blocked traffic with the routine noise folded away.
- The server answers on 127.0.0.1 only, and only requests whose Host
  header is 127.0.0.1 or localhost.
- The page shows the time of the last good sync. Hours or days with
  no data are shown as "no data", never as zero.
- A "Sync now" button is the only request that changes anything. The
  server accepts it only from its own page.

Gate: double-click works from a cold start, the page loads in under
2 seconds on a week of data, and a failed sync is visible on the page.

Gate status, 2026-11-16:

| Gate | Result |
|---|---|
| Cold start | Pass. The owner opened the dashboard by double-click on 2026-11-17. The command the launcher runs answers after 11.9 seconds, sync included; a second launch finds it in 0.2 seconds and starts nothing |
| Page load | Pass. 25 ms to load, data on screen at 40 ms, with 8,557 usage rows and 4,363 flows stored |
| Failed sync visible | Pass, by test, and seen on the page against a fake router whose flow source fails. Since the Codex gate review this includes a Sync now request that does not complete |

Codex gate review ([PHASE_2_GATE_REVIEW.md](docs/how-it-was-built/PHASE_2_GATE_REVIEW.md)), what was taken:

| # | Finding | Taken | How |
|---|---|---|---|
| 1 | Hours without data shown as zero | Yes | Each period says how many of its hours have data. None: "No data". Some: the total says "from N of 24 hours with data" |
| 2 | A second launch during a slow first sync reports "another program" | In part | The second launch waits up to 2 minutes for the first to answer. Not taken: refusing redirects in the check, which needs a hostile program already on this PC |
| 3 | The page can be shown inside another site; Origin rules loose | In part | `frame-ancestors 'none'` added. Not taken: stricter Origin rules; the one request they guard only runs a read-only sync |
| 4 | A failed Sync now request vanishes | Yes | It stays in the alert until a later request completes |
| 5 | Blocked counts include the hour in progress | Wording | The page now says blocked counts run up to now |
| 6 | Blocked lists cut without saying so | Yes | "Showing the latest N of M" when cut |

Codex re-review of `ca718a0`, both taken:

| # | Finding | How |
|---|---|---|
| 1 | A failed Sync now error is lost if the reload fails too | The error is shown before the page reloads |
| 2 | Empty or partial rankings imply a full quiet period | "No traffic in the N of 24 hours with data", and "Ranked from N of 24 hours with data" under a partial ranking |

Codex review of `ca718a0..9362815` ([REVIEW_9362815.md](docs/how-it-was-built/REVIEW_9362815.md)):

| # | Finding | Taken | How |
|---|---|---|---|
| 1 | Gate 4 closed with a different measurement | No, owner's decision | The owner overruled the finding and keeps gate 4 closed on the all-device 1W comparison |
| 2 | Old flows that carried several rules kept only the first | No | Checked 2026-11-17: every flow the router holds since setup carries only its two built-in rules, so no stored row hides an owner rule |
| 3 | Routine rules are matched by name | No | Simple and enough while the owner does not name a rule of his own after a built-in one. The router does mark its built-in rules (PREDEFINED_FIREWALL_RULE); switching to that needs a database change, to be weighed when the owner creates rules |
| 4 | Apps not used recently keep an old category name | No | Checked 2026-11-17: no stored app carries "TopSites-Adult" |
| 5 | The alert claims the page shows old data | Yes | It now says whether the sync ran could not be confirmed |

## Phase 3. Report and summaries

| Rule | Data | Needs |
|---|---|---|
| New device | devices | Nothing |
| New application for a device | app usage | Nothing |
| Upload well above the device's own usual | app usage, bytes up | 7 days of history |
| Device hit an owner block rule | blocked flows that are not routine (D4) | Nothing |

- The report lists what was stored since the last report the page
  finished showing. It goes by when a row was stored, not when the
  event happened, so late rows are not missed.
- A flag is unique per rule, device, subject and day. Running the
  rules again adds no duplicates.
- Summaries from templates, for example: "Samsung TV used 6
  applications, mostly Netflix and YouTube. 1.2 GB down, 30 MB up.
  Nothing new."
- Known noise: 4 of the 12 known devices use a randomized MAC
  address. If a phone rotates it, the phone shows up as a new device.

Deferred: volume anomaly, activity outside usual hours, and every
rule that needs destinations.

As built (`netdash/survey.py`), choices made while building, open to
change:

| Choice | Value |
|---|---|
| When rules run | After every sync, on everything stored. A failed run shows in the sync alert as "Flags" and stores nothing |
| Days | Local calendar days |
| New application | Only once the device has 7 days of history, otherwise the first sync would flag every app it ever used. Only first uses in the last 7 days. One flag per device and app. An hour counts as use from 1 MB, so a page or an ad touching an app's servers is not flagged (owner, 2026-11-18, after a 968 byte "Apple TV+" flag) |
| Upload spike | A day's upload above 3 times the device's usual and at least 100 MB above it. Usual is the median of the 7 days before, counting only days with every hour read, at least 5 of them. Only from the 8th day after a device's first traffic, because the first day is usually partial. The upload must also be at least 5% of that day's download: downloading sends back about 2% as acknowledgements (owner, 2026-11-24, after a TV streaming 6.7 GB was flagged for 124 MB up) |
| Owner rule hit | One flag per device, rule and day, with the number of blocks |
| Severity | Upload spike high; owner rule hit and new device medium; new application low |
| Since you last looked | Since the Overview last finished showing the report, in a visible tab. Viewing the Report tab does not count |
| Summary period | The last 24 closed hours |

Gate: a seeded test database produces the expected flags, and a sync
after a 48 hour gap restores the gap and reports from the last look.

Gate status, 2026-11-17:

| Gate | Result |
|---|---|
| Seeded database | Pass, 27 tests in `tests/test_survey.py`, and seen on the page against the same data. Codex's extra seeds (partial baseline days, a first use found later) are now tests and pass. Upgrade and backfill seeds from the re-review: not taken, see below |
| Gap of 48 hours | Pass, 2026-11-17, simulated against the real router on a copy of the real database. The last 48 hours were erased and every last sync and the last look moved back 48 hours. One sync (16 s) read all 48 hours again: 3,360 usage rows, identical per hour, and all 1,581 blocked flows. The report counted from the last look. The real data has no flags yet, so flags in the report are proven by the seeded tests |

Codex gate review ([PHASE_3_GATE_REVIEW.md](docs/how-it-was-built/PHASE_3_GATE_REVIEW.md)), all taken in their
simplest form:

| # | Finding | How |
|---|---|---|
| 1 | Marking a report seen by clock time can skip a flag | Seen is marked by storage order (the flag's row number), which only grows. The page sends back the receipt it was given; the server accepts only one it could have issued |
| 2 | A late or hidden Overview can mark a report seen | A view that finishes after another one started is discarded. Seen is sent only in a visible tab, after the report is painted |
| 3 | A day with one hour read counts as a baseline day | A baseline day counts only if all of its hours were read (23 or 25 on the days the clocks change) |
| 4 | A first use found later leaves two flags for one app | One new application flag per device and app, updated in place |
| 5 | An owner rule count shrinks as the week slides | Counts cover whole local days |
| 6 | A summary says "no traffic" when nothing was read | It says "no data for the last 24 hours". Devices with neither traffic nor news are still left out, by choice |
| 7 | Bad seen requests can break the response | The body length and the receipt are checked before anything is read or stored |

Not taken: the new application rule's learning week counts 168 hours,
one hour off a calendar week on the days the clocks change.

Codex re-review of `2b39abd` ([PHASE_3_RE_REVIEW.md](docs/how-it-was-built/PHASE_3_RE_REVIEW.md)):

| # | Finding | Decision |
|---|---|---|
| 1 | A status request that fails replaces the Overview, but its report is still marked seen | Taken. A failed status leaves the view on screen and says "Sync state could not load". Checked on the page with status forced to fail |
| 2 | Upgrading from the earlier build can replay seen flags and duplicate new application flags | Not taken. There is one install, and its database holds 0 flags, so nothing can replay or duplicate. Its old `sessions` table holds two times and is unused |
| 3 | Hours filled in later can move a first use into the learning week and leave its flag | Not taken. Only hours re-read within the last 24 can change, so the first use moves by less than a day, and only at the end of the learning week. The flag still names an app the device started using |
| 4 | A receipt the server did not hand out is accepted; looking again without new flags keeps the old "since" time | First part not taken: only the page sends receipts, and only ones it was given. Second part taken: every look moves the time. It would otherwise stay at the first look while no flags arrive, which is the case today |
| 5 | A quiet summary with few hours read says "no traffic in the last 24 hours" | Taken. It says "had no traffic. Data covers N of the last 24 hours" |

On real data on 2026-11-17 the rules raise nothing: the router is 7
days old, so the new application and upload rules start on 2026-11-18;
the owner has no block rules; no device has joined since the first
sync.

## Phase 4. Model analysis of flagged cases

- Case builder: one flag becomes one evidence bundle. The bundle in
  `prompts/decompose_flow.md` is rewritten for the evidence that
  exists: app usage and blocked flows.
- Ollama client, structured output, answer validation, one retry.
- "Analyze" button on any flag. Answers stored with model name and
  prompt version.

Implemented with an optional `analysis.model` setting. Analyze reuses a
saved answer only while its evidence, model tag and prompt version match.
Offline tests cover case scoping, validation, retry and storage. The
real-case gate is pending.

Gate: the owner reviews 10 real cases. Every evidence reference valid,
and the write-up useful in at least 8 of 10.

## Phase 5. Daily report

Windows only, optional, off until installed. Decisions D6 to D8.

- `netdash/daily.py`: one run. It stops unless the time is from 11:00
  to 12:00, today's report is not done, and the router's address
  answers with the hardware address recorded at installation. Then it
  syncs, picks out yesterday, writes `data/report.html` and notifies.
- `netdash/windows.py`: hardware address lookup, notification, and the
  Windows schedule (every 5 minutes from 11:00 to 11:55, also on
  battery, only while the owner is signed in, no admin rights).
- If the dashboard is open, the run asks it to sync. If both sync at the
  same moment, the second waits for the first.
- A new device belongs to the day the router first saw it, not the day
  it was stored: the sync that finds it runs the next morning.
- A failed run says so once a day and tries again until noon. A quiet
  day shows nothing.
- `data/daily.json` holds the home hardware address and the last day
  done.

Gate: the tests pass, a real run on a copy of the database gives
yesterday's flags, the notification opens the page on a click, the
schedule starts a run when the laptop comes on after 11:00, and another
network shows nothing.

Gate status, 2026-12-28:

| Gate | Result |
|---|---|
| Tests | Pass, 207 in all with the router identity check (D5), 28 of them for the daily report |
| Real run on a copy | Pass, with the confirmed router. 12 seconds, all 24 hours of yesterday read, totals equal to an earlier check. With a router not confirmed, the run was refused and said so |
| Another network | Pass, by test, and on the real network with another hardware address recorded |
| Notification | Shown and kept by Windows, also without a console. The click is not tested yet |
| Laptop on after 11:00 | In part. A task whose start had passed ran at its next repetition. A real start after 11:00 is not tested yet |

Fresh Claude review of the uncommitted branch, 2026-12-28:

| # | Finding | Taken | How |
|---|---|---|---|
| 1 | The schedule was stored in world time, so from 28 March 2027 it would start at 12:00 and do nothing | Yes | The start is stored without an offset |
| 2 | The daily run and a dashboard syncing at the same moment: one fails with "database is locked" | Yes | The second waits, up to 10 minutes |
| 3 | An upload flag raised during a day stays when the whole day no longer meets the 5% rule | Yes, for the daily report | The report checks the whole day. The dashboard keeps the old flag, as before |
| 4 | A write cut short could damage `data/daily.json` and stop the report for good | Yes | Written aside, then replaced |
| 5 | A day with unread hours could be reported as quiet | Yes | It is a failure, and tried again |
| 6 | Windows stopped a run still going at 11:59 | Yes | It may finish |
| 7 | With notifications off, the question box holds back retries. A broken config is told on other networks too. A dashboard closed in the middle of a sync gives one false failure notice. After a router reset, devices may show as new again | No | Rare, visible, and nothing is lost |

## Later

NetFlow destinations. The 10 minute test with sampling off showed:

| Measured | Result |
|---|---|
| Records | 8,602, from 7 devices to 252 destinations |
| Device identity | Outbound records carry the device's MAC address |
| Completeness | 245 kB/s against 253 kB/s on the router's WAN counters (windows not exactly matched) |
| Router load | CPU 21 to 42 percent over three readings, no export-off baseline |
| Volume | About 1.2 million records a day, so it needs aggregation |

It also needs an always-on listener, a fixed address for the PC, a
firewall rule, and an answer to who operates an IP address. Codex
findings 2, 4 and the UDP half of 7 apply when it is picked up.

After the main implementation is complete, pick up the
[OpenWrt adapter task for the ASUS TUF-AX6000](Modular-router-implementation-plan.md#follow-up-openwrt-adapter).

Also later: hostnames from a DNS source, blocking from the dashboard,
and a gateway that logs allowed flows.

## Risks

| Risk | Likelihood | Response |
|---|---|---|
| A Network update changes the internal `/v2/api` endpoints | High over a year | A failed query stops that source with a clear message and stores nothing; then re-run the probe |
| Dashboard stays closed more than 7 days | Medium | Older hours show as "no data" |
| A sync fails or is cut short | Medium | Sync rules 2 and 3, last good sync shown on the page |
| The API key is captured on the LAN | Low | https only, redirects refused, view-only key (D1) |
| A phone rotates its MAC address | Medium | Shows as a new device; accepted for version one |
| Model invents an explanation | High without controls | Evidence references validated, "unknown" as default |
| A friend's router exposes less | High | Capability flags, reduced dashboard |

## Codex review of draft 2: what was taken

| # | Finding | Taken | How |
|---|---|---|---|
| 1 | Admin key exposed on the LAN | Yes | https only and redirects refused, in code and tested. View-only key is D1. Certificate pinning only if D1 fails. No secret store |
| 2 | NetFlow test cannot pass the criteria | Parked | With NetFlow |
| 3 | Sync can advance past incomplete history | Yes, simply | Sync rules 1 to 3. No lateness measurement, no watermark tables |
| 4 | Record identity for NetFlow | Parked | With NetFlow |
| 5 | App usage key | Yes | Window end in the key, app key through the adapter, one resolution |
| 6 | Report after a failed sync | Yes, simply | Report by stored time, unique flags, one launcher instance |
| 7 | Listener boundaries | In part | Host check on the web server. The UDP half is parked |
| 8 | Labels and gates | Yes | Probe label fixed, "no data" shown, check count no longer quoted |
| | Scope cuts | Yes | Volume and usual-hours rules deferred |
| | Missing risks | In part | Failed sync and MAC rotation added. The rest belongs to NetFlow |
