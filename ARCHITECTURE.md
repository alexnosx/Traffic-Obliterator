# Architecture (draft 2, 2026-11-16)

How the system works, what it can and cannot see, and why. The phase
plan and the open decisions are in PLAN.md. Everything marked
"verified" was measured against the owner's router on 2026-11-16;
everything else is labelled.

## The constraint that shapes everything

The router is a UniFi Dream Router 7 (UDR7), Network 11.0.99, firmware
6.0.17, set up on 2026-11-10. Ubiquiti documents that this model logs
blocked flows only. It never records allowed connections, so the router
API cannot answer "where did each device call". The API does answer
"which applications did each device use, and how much".

Allowed traffic is available only as a NetFlow (IPFIX) stream that the
router pushes to a collector. It is not stored on the router, so
whatever the PC does not receive is lost. NetFlow is parked until
version one works.

## What the router provides

| Data | Source | Status | Limits |
|---|---|---|---|
| Devices | GET `/v2/api/site/{site}/clients/active` and `/clients/history` | Verified: 8 active, 12 known | 4 of 12 use a randomized MAC address |
| App usage per device | GET `/v2/api/site/{site}/traffic?start=&end=` | Verified: 9 devices, 72 apps | One total per device per app per queried window. Apps are numeric |
| App and category names | GET `/integration/v1/dpi/applications`, `/dpi/categories` | Verified: 2,127 apps, 35 categories, 72 of 72 resolved | Key is category x 65536 + application |
| Blocked flows | POST `/v2/api/site/{site}/traffic-flows` | Verified: 4,324 flows, paging and time filters work | Router keeps about 10,000. About 700 a day now, so about 14 days |
| Allowed flows | Same endpoint | Verified absent | Not recorded on this model |
| Allowed traffic stream | NetFlow (IPFIX v10) to a UDP collector | Verified in a 10 minute test: 8,602 records, device MAC on outbound records | Push only, no history, no hostnames. Parked |
| Syslog export | Activity Logging | Not usable | Ubiquiti: traffic logs "in a future release" |

Verified: the app usage endpoint answers hour-sized windows back to
the router's first day, and 24 hourly queries add up to one 24 hour
query. The router's own retention settings say 5-minute data is kept
24 hours, hourly data 168 hours, daily data 2,160 hours. What the
endpoint returns for hours older than 168 hours is not yet observed.

The router's category list labels category 28 "TopSites-Adult". Its
catalog puts only AI services in it (ChatGPT, Claude, DeepSeek,
Perplexity, Grok, Poe, NotebookLM, Midjourney, Suno), so the UniFi
adapter renames it "AI assistants". The rename applies only while the
router still uses that exact name for category 28.

The `/v2/api` endpoints are internal and undocumented. A Network
update can change them without notice.

## Components

    router API  ->  adapter (unifi)  ->  collector  ->  SQLite
                                                          |
              +-----------------+-------------------------+
              v                 v                         v
           rules            summaries            web server (127.0.0.1)
              |                 |                         |
            flags  ---------> report  ------------> dashboard page
              |
        case builder  ->  local model  ->  analyses (advice only)

    Later, parked:  router NetFlow  ->  listener  ->  SQLite

| Module | Responsibility | Status |
|---|---|---|
| `netdash/adapters/base.py` | Normalized records and capability flags | Built |
| `netdash/adapters/unifi.py` | Translates UniFi responses to records | Built |
| `netdash/trust.py` | Sends credentials only to the router the user confirmed | Built |
| `netdash/probe.py` | Read-only connection test | Built |
| `netdash/netflow_test.py` | Records and decodes a NetFlow sample | Built, test done |
| `netdash/store.py` | SQLite schema, keyed writes | Built |
| `netdash/collector.py` | Sync, per source | Built |
| `netdash/survey.py` | Rules that raise flags, the since-last-look report, a summary per device | Built |
| `netdash/analysis.py` | Local Ollama client, case builder, answer checks | Built |
| `netdash/daily.py` | One daily run: when to run, what happened yesterday, the report page | Built |
| `netdash/windows.py` | Hardware address lookup, notification, Windows schedule | Built |
| `netdash/web/` | Local server, JSON endpoints, the page | Built |

The core (store, collector, rules, web) sees only the records in
`base.py`.

## Data model

| Table | Key | Holds | Written by |
|---|---|---|---|
| `devices` | mac | name, vendor, kind, link, first and last seen | collector |
| `apps` | app_key | app name, category name | collector |
| `app_usage` | mac, app_key, window_start, window_end | bytes up, bytes down, active seconds | collector |
| `flows` | flow_id | time, device mac, remote ip, port, protocol, service, country, bytes, direction, action, policy, count | collector |
| `sync_state` | source | last good sync | collector |
| `synced_hours` | hour | which hours of app usage were read | collector |
| `seen` | last flag seen | which flags the Overview has shown, and when | web server |
| `flags` | rule, device, subject, day | severity, title, detail, event time, stored time | rules, after every sync |
| `analyses` | flag sequence, model tag, prompt version | evidence snapshot, validated answer | flag analysis |

`flows.flow_id` is the router's own id. Inbound flows from the
internet name the router itself as the device; it is not in
`devices`.

An hour that was read and has no rows is a quiet hour and is shown as
zero. An hour that was never read is shown as "no data".

Each adapter names the block policies that are routine noise. The
page counts those and does not list them. Every row in `devices`,
`app_usage` and `flows` also records when it was first stored; the
report goes by that time.

## How a sync works

1. A run fixes "now" once and uses it as the upper bound of every
   query.
2. It reads everything since the last good sync, and always at least
   the last 24 hours.
3. Rows are keyed. Reading a row again replaces it and never adds one.
4. Each source is written in one transaction. The last good sync time
   moves only when that transaction commits. A run that fails leaves
   the database as it was.

| Source | Paging | Key |
|---|---|---|
| Devices | None | mac |
| App names, read on every sync | 200 per page | app_key |
| App usage, in closed hours, at most 7 days back | None | mac, app_key, window_start, window_end |
| Blocked flows | 200 per page | flow_id |

A 500-row flow page timed out once at 20 seconds, so pages are 200 and
the timeout is 60 seconds.

How long the dashboard can stay closed without losing data:

| Data | Survives a gap of | Then |
|---|---|---|
| Blocked flows | About 14 days at the current rate | Oldest flows are gone |
| App usage, hourly | 7 days (router setting, unverified) | Older hours show as "no data" |

## Adapter contract, as changed in Phase 1

A query that fails raises `RouterError`. It is never returned as
empty data.

| Record | Change | Why |
|---|---|---|
| `Device` | Add `first_seen_ms`, `last_seen_ms` | The router remembers devices from before the first sync |
| `Flow` | Add `flow_id`, `policy`, `count` | Keyed writes, blocked reason, router pre-aggregates repeats |
| `Flow` | `dest_*` fields mean the remote side in both directions | The router puts the device in `destination` for inbound flows |
| `AppUsage` | Add `app_key` (opaque, made by the adapter) and `activity_seconds`; `app` and `category` carry names | The core keys on `app_key` and never interprets it |
| Capabilities | `CAP_FLOWS` means allowed destinations; the UDR7 declares `CAP_DEVICES`, `CAP_APP_USAGE`, `CAP_BLOCKED`, `CAP_BACKFILL` | The dashboard hides what a router cannot feed |

## Process model

`Open Dashboard.bat` starts the web server on 127.0.0.1, runs a sync,
and opens the browser. A second double-click finds the server running
and only opens the browser. Closing the launcher window stops the
server. Nothing runs in the background, unless the daily report is
installed.

The daily report is a Windows scheduled task that starts
`python -m netdash.daily` every 5 minutes from 11:00 to 11:55. The first
run that succeeds marks the day done in `data/daily.json`, and the later
ones stop at once. If the dashboard is open, the run asks it to sync
over `/api/sync`; otherwise it syncs itself. If both still sync at the
same moment, the second waits for the first.

The server handles one request at a time, so the database needs no
locking. The page's "Sync now" button runs a sync inside the server,
and the outcome of the last sync is kept in memory for the page to
show.

## Security and privacy

- The API key lives in `config.json`; history lives in `data/`. Both
  are gitignored. Nothing is sent off the PC.
- The key belongs to an admin account, so the router would accept
  writes. The code sends GET requests and one search POST
  (`traffic-flows`), nothing else. A view-only key is decision D1 in
  PLAN.md.
- The client refuses plain http and refuses redirects, so the key is
  only ever sent to the configured address.
- UniFi consoles have a self-signed certificate, so no authority
  vouches for it. `netdash/trust.py` pins it instead: the user confirms
  the router once, and its SHA-256 fingerprint is kept per address in
  `data/trusted_routers.json`, on that computer only.
- The check runs inside every new connection, after the TLS handshake
  and before the first byte of the request. So it covers the dashboard,
  the connection test, the command line sync, and a laptop that changes
  network while the dashboard is open. A request that nobody prepared
  with the question is refused too.
- A sync that meets another device stops there, stores nothing from it,
  and shows the reason once. Only the connection test can accept a new
  router, with typed words. Without a terminal nothing is asked and
  nothing is sent.
- Limits: the first confirmation relies on the user being at home. A new
  router certificate, after a reset for example, has to be confirmed
  again. `verify_tls: true` uses the normal certificate check instead.
- The web server binds 127.0.0.1, answers only requests whose Host
  header is 127.0.0.1 or localhost, and has no login.
- POST requests carry JSON and reject a foreign Origin. This applies
  to Sync now, report receipts and flag analysis.
- The daily run first asks the local network which hardware address
  answers at the router's address. If it is not the one recorded at
  installation, the run stops without a word. This only tells networks
  apart. At home, the certificate check above decides whether the key is
  sent, and a router that is not trusted is reported as a failed run.
- The daily notification carries a count only, because it can appear on
  a shared screen. `data/report.html` is replaced by every run, holds no
  script and loads nothing. The scheduled task has no admin rights.
- The page runs no inline script and loads nothing from outside
  (content security policy `default-src 'self'`). Names that come from
  the network are written as text, never as HTML.
- The model advises. With analysis enabled, one case goes to Ollama at
  `127.0.0.1:11434`. Use an installed model with Ollama's cloud features
  disabled. The prompt treats case content as data. Model output never
  triggers an action.

## Known limits

- No destinations in version one. The API has none for allowed
  traffic.
- All blocked flows so far come from the router's two built-in rules:
  "Block Invalid Traffic" (stray packets from closed connections) and
  "Block All Traffic" (internet probes aimed at the router). Both are
  stored and counted as routine, not listed (PLAN.md, D4).
- A flow can carry several rules (70 of 4,680 in the first week). The
  stored rule is the first one that is not routine, so a rule the owner
  creates is never hidden behind a built-in one.
- A phone that rotates its randomized MAC address appears as a new
  device.
- The router is 6 days old, so every baseline starts on 2026-11-10.
