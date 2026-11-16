# Implementation plan (draft 1, 2026-11-16)

## Goal

Double-click a launcher and get a local page that shows what every
device on the home network did, where it called, what changed since
the page was last opened, and short written summaries. Destinations
can be marked okay or not okay. Flagged traffic can be handed to a
local model for a deeper written breakdown. Router-specific code sits
behind one adapter so the project can be shared.

## Principles

1. Read-only toward the router. Version one sends queries only.
2. Rules detect, the model explains, the owner decides. No model
   output ever triggers an action.
3. Everything stays on the PC: database, key, model. The page is served
   on 127.0.0.1 only.
4. The core never touches router-specific data. Adapters translate.
5. Each phase ends at a gate. No phase starts until its gate passes.

## Architecture

    router  ->  adapter  ->  collector  ->  SQLite  ->  survey rules  ->  flags
                                              |                            |
                                          web server                  case builder
                                              |                            |
                                        dashboard page  <-  analyses  <-  local model

Planned modules:

    netdash/adapters/        router adapters (base and unifi exist)
    netdash/store.py         SQLite schema and queries
    netdash/collector.py     sync since last run, dedupe, backfill
    netdash/survey/rules.py  detection rules, produce flags
    netdash/survey/report.py since-last-open report
    netdash/summaries.py     template sentences per device
    netdash/llm/client.py    local model client (Ollama first)
    netdash/llm/decompose.py case builder, call, answer validation
    netdash/web/server.py    local web server and JSON endpoints
    netdash/web/static/      the dashboard page
    prompts/                 versioned prompts
    Open Dashboard.bat       launcher

Tables: devices, destinations (with marking and note), flows,
app_usage, sessions (each time the dashboard was opened), flags,
analyses (model answers, with model name and prompt version),
known_destinations, sync_state.

## Phases

### Phase 0. Connection test (built, waiting to be run)

Gate: probe_result.json shows which data the API key can read.

Branches:
- Flows readable with the key: continue as planned.
- Flows not readable: use a dedicated local read-only admin account
  for the adapter, or take flows from the router's log export
  (System Logging / SIEM integration). Decide together before Phase 1.

### Phase 1. Collector and database

- UniFi adapter: get_devices, get_flows, get_app_usage, mapped to the
  normalized records, with paging over a time range.
- SQLite store. Ingest is idempotent: running twice adds nothing.
- Sync from the last stored timestamp, so a gap is backfilled from
  whatever history the router still holds.
- "Block Invalid Traffic" entries stored but tagged as routine noise.

Gate: for one 24 hour window, device count equals the router UI and
total traffic is within 5 percent of the router's Activity page.

### Phase 2. Dashboard page

- Local server, launcher that starts it and opens the browser.
- Views: overview, devices, one device (destinations, apps, timeline),
  destinations registry with marking and notes, blocked traffic.
- Sections a router cannot feed are hidden, driven by capabilities.

Gate: double-click works from a cold start, a marking survives a
restart, the page loads in under 2 seconds on a week of data.

### Phase 3. Survey, report, summaries

- Rules: new device, new destination for a device, contact with a
  destination marked not okay, upload spike, volume anomaly against
  the device baseline, activity outside usual hours, unusual port or
  protocol, new country for a device.
- Since-last-open report: what changed, ordered by severity, then a
  short paragraph per device.
- Summaries from templates, for example: "Samsung TV talked to 14
  destinations, mostly Samsung and Netflix. 1.2 GB down, 30 MB up,
  evenings only. Nothing new."
- Baseline rules stay quiet until a device has 7 days of history.

Gate: a seeded test database produces the expected flags, and the
report is correct after a real gap of at least 48 hours.

### Phase 4. Model decomposition of flagged cases

- Case builder: one flag becomes one evidence bundle (see
  prompts/decompose_flow.md). Repeated flows are aggregated.
- Local known-destinations table attached to the bundle, so the model
  is told who operates a domain instead of guessing.
- Ollama client, structured output, answer validation, one retry.
- Page: "Analyze" button on any flag. High severity flags are analyzed
  automatically when the dashboard opens. Answers are stored with the
  model name and prompt version.
- The suggested marking is displayed as advice next to the owner's
  own marking controls.

Gate: the owner reviews 10 real cases. Zero invented destination
owners, every evidence reference valid, and the write-up judged useful
in at least 8 of 10.

### Phase 5. Later, each item its own decision

- Cleartext enrichment: DNS query log, then targeted packet capture
  for one flagged device, feeding the "payload" field of the case.
- Background collector that starts with Windows, if router history
  proves too short for backfill.
- Blocking from the dashboard. This ends read-only and needs its own
  design.
- A second router adapter, once a friend with that router can test it.

## Risks

| Risk | Likelihood | Response |
|---|---|---|
| API key cannot read flows on Network 11.0.99 | Medium | Phase 0 branches |
| Router keeps too little flow history for backfill | Medium | Background collector moves from Phase 5 to Phase 1 |
| Model invents who owns a domain | High without controls | Known-destinations table, "unknown" as the default, validation, unverified label |
| Text inside hostnames or payloads steers the model | Low | Case content declared as data in the prompt, output never acts |
| Anomaly rules are noisy in the first week | High | Baseline rules wait for 7 days of history |
| A friend's router exposes no flow data | High | Capability flags, reduced dashboard |

## What the model can and cannot see

Phases 1 to 4 work on metadata: destination, protocol, volume, timing,
country. That supports "who did this device talk to and does the
pattern look normal". Message contents enter only in Phase 5, and only
for protocols that are not encrypted.
