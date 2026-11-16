# Implementation plan (draft 2, 2026-11-16)

Replaces draft 1. ARCHITECTURE.md explains how the system works and
holds the measurements this plan relies on.

## What changed since draft 1

1. The router (UniFi Dream Router 7) logs blocked flows only. Draft 1
   assumed the flow log would show where each device called. It cannot.
2. Per-device application usage, with names, is readable. That becomes
   the backbone of version one.
3. Allowed traffic exists only as a NetFlow stream. Whether it is good
   enough is being tested.

## Open decisions

| # | Decision | Recommendation | Settled by |
|---|---|---|---|
| D1 | Destination source | Adopt NetFlow only if it passes the four criteria below | NetFlow test, in progress |
| D2 | Version one without destinations | Yes. Build Phases 1 to 3 now, they do not depend on D1 | Owner |
| D3 | Always-on component | Only with NetFlow | Follows D1 |
| D4 | Known-destinations source | Undecided | Before Phase 4 |
| D5 | Roles | Assumed: Claude builds, Codex reviews at each gate, the owner approves each commit | Owner |

### D1 criteria for adopting NetFlow

| # | Criterion | Pass |
|---|---|---|
| 1 | Records name the local device | At least 90 percent of outbound records carry a private source address or a source MAC |
| 2 | Export is complete with Sampling Mode Off | Bytes in a 10 minute capture within 20 percent of the router's own WAN counters for the same window |
| 3 | The router copes | No slowdown noticed by the owner, router CPU below 70 percent during the capture |
| 4 | Volume is storable | Projected database growth under 500 MB a month |

If any criterion fails, version one ships without destinations and the
question moves to Phase 5 (DNS logging, or a gateway that logs allowed
flows).

## Goal

Version one: double-click a launcher and get a local page that shows
every device on the home network, which applications it used and how
much, what the router blocked, what changed since the page was last
opened, and a short written summary per device.

Destinations (who each device talked to, marked okay or not okay) are
added only if D1 passes.

## Principles

1. Read-only toward the router API. NetFlow is a router setting the
   owner switches on by hand.
2. Rules detect, the model explains, the owner decides. No model
   output ever triggers an action.
3. Everything stays on the PC. The page is served on 127.0.0.1 only.
4. The core never touches router-specific data. Adapters translate.
5. Each phase ends at a gate. No phase starts until its gate passes.
6. Each phase gets a task-level plan with tests before it is built.

## Phases at a glance

| Phase | Delivers | Build | Calendar wait | Depends on |
|---|---|---|---|---|
| 0. Connection test | What the key can read | Done | None | None |
| 0b. NetFlow test | D1 answer | Listener done | One 10 minute capture | Owner enables NetFlow |
| 1. Collector and database | History on the PC | 1 to 2 sessions | 24 hours for the gate | Review of this plan |
| 2. Dashboard page | The page | 2 sessions | None | Phase 1 |
| 3. Survey and summaries | Flags, report, summaries | 2 sessions | 48 hour gap for the gate | Phase 2 |
| N. NetFlow ingest | Destinations | 2 sessions | 24 hours for the gate | D1 passes, Phase 1 |
| 4. Model analysis | Written breakdown of flags | 2 sessions | Owner reviews 10 cases | Phase 3 |
| 5. Later | See below | Each its own decision | | |

A working version one (Phases 1 to 3) is 5 to 6 build sessions plus
72 hours of gate waits. At one session a day, the waits overlap with
the building and version one lands about a week after the first
session.

Timing matters for Phase 1. If the router's retention settings mean
what they say, hourly history older than 7 days is thinned to daily.
The router turns 7 days old on 2026-11-17 at about 21:00. Every day
without a first sync after that loses one day of hourly history.

## Phase 0. Connection test (done)

All 11 checks pass. Devices, app usage, app names and blocked flows
are readable with the API key. Allowed flows are not recorded.

## Phase 0b. NetFlow test (in progress)

A listener records what the router exports for 10 minutes and decodes
it. Gate: the four D1 criteria are answered with numbers.

## Phase 1. Collector and database

- Adapter contract changes listed in ARCHITECTURE.md.
- UniFi adapter: `get_devices`, `get_app_usage`, `get_flows` (blocked),
  app name catalog.
- SQLite store with keyed, idempotent writes.
- Collector: sync each source from its cursor.
- First task: one query to verify that app usage can be read in
  hour-sized windows over the last 7 days. If not, windows are daily
  and the odd-hours rule in Phase 3 is dropped.
- Tests run against a fake adapter and recorded responses with device
  names and addresses replaced.

Gate:
1. A second sync right after the first adds 0 rows.
2. Device count equals the router UI.
3. For one 24 hour window, per-device traffic is within 5 percent of
   the router's Activity page.
4. Blocked flow count for that window equals the router's own count.

## Phase 2. Dashboard page

- Local server and a launcher that starts it, syncs, opens the browser.
- Views: overview, devices, one device (apps, hourly timeline, blocked
  traffic), blocked traffic with the routine noise folded away.
- Sections a router cannot feed are hidden, driven by capabilities.

Gate: double-click works from a cold start, and the page loads in
under 2 seconds on a week of data.

## Phase 3. Survey, report, summaries

| Rule | Data | In version one |
|---|---|---|
| New device | devices | Yes |
| New application for a device | app usage | Yes |
| Upload spike | app usage, bytes up against baseline | Yes |
| Volume anomaly | app usage against baseline | Yes |
| Activity outside usual hours | hourly app usage | Yes, if hourly windows are verified |
| Device hit an owner block rule | blocked flows that are not routine noise | Yes |
| New destination for a device | allowed flows | Only with D1 |
| Contact with a destination marked not okay | allowed flows | Only with D1 |
| New country, unusual port | allowed flows | Only with D1 |

- Since-last-open report: what changed, ordered by severity, then a
  short paragraph per device.
- Summaries from templates, for example: "Samsung TV used 6
  applications, mostly Netflix and YouTube. 1.2 GB down, 30 MB up,
  evenings only. Nothing new."
- Baseline rules stay quiet until a device has 7 days of history.

Gate: a seeded test database produces the expected flags, and the
report is correct after a real gap of at least 48 hours.

## Phase N. NetFlow ingest (only if D1 passes)

- Listener as a scheduled task at logon, accepting datagrams from the
  router's address only.
- Records normalized into `flows`, destinations registry with okay and
  not okay markings and notes.
- Fixed address for the PC on the router.
- The three destination rules from the Phase 3 table.

Gate: the listener survives a reboot, 24 hours of records are stored,
a marking survives a restart, and criterion 2 of D1 holds over 24 hours.

## Phase 4. Model analysis of flagged cases

- Case builder: one flag becomes one evidence bundle. The bundle in
  `prompts/decompose_flow.md` is rewritten for the evidence that
  exists: app usage and blocked flows, plus allowed flows with D1.
- Ollama client, structured output, answer validation, one retry.
- "Analyze" button on any flag. Answers stored with model name and
  prompt version. The suggested marking is advice only.

Gate: the owner reviews 10 real cases. Zero invented owners, every
evidence reference valid, and the write-up useful in at least 8 of 10.

## Phase 5. Later, each item its own decision

- Hostnames from a DNS source.
- Blocking from the dashboard. This ends read-only.
- A second router adapter, once someone with that router can test it.
- A gateway that logs allowed flows (UCG Max, UCG Fiber, UDM Pro).

## Risks

| Risk | Likelihood | Response |
|---|---|---|
| A Network update changes the internal `/v2/api` endpoints | High over a year | Store the Network version, re-run the probe when it changes, fail with a clear message |
| App usage cannot be read in hourly windows | Medium | Daily windows, drop the odd-hours rule |
| NetFlow with sampling off loads the router | Medium | D1 criterion 3, fall back to no destinations |
| NetFlow records show only the router's own address | Medium | D1 criterion 1 |
| PC is off, NetFlow traffic is lost | Certain | Shown on the page as a gap, never as silence |
| Dashboard stays closed more than 7 days | Medium | Hourly detail degrades to daily; the page says so |
| Model invents who owns a destination | High without controls | Known-destinations table, "unknown" as default, validation |
| Anomaly rules are noisy at first | High | Baseline rules wait for 7 days of history |
| A friend's router exposes less | High | Capability flags, reduced dashboard |
