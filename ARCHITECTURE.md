# Architecture (draft 1, 2026-11-16)

How the system works, what it can and cannot see, and why. The phase
plan is in PLAN.md. Everything marked "verified" was measured against
the owner's router on 2026-11-16; everything else is labelled.

## Open decisions

| # | Decision | Recommendation | Settled by |
|---|---|---|---|
| D1 | Where allowed traffic (destinations) comes from | NetFlow export, if the test passes the criteria in PLAN.md | NetFlow test, in progress |
| D2 | Does version one ship without destinations | Yes. Devices, app usage and blocked traffic first | Owner |
| D3 | Is there an always-on component | Only if D1 = NetFlow. Otherwise sync on open is enough | Follows D1 |
| D4 | Source of the known-destinations table | Undecided. Only matters once destinations exist | Before Phase 4 |

## The constraint that shapes everything

The router is a UniFi Dream Router 7 (UDR7), Network 11.0.99, firmware
6.0.17, set up on 2026-11-10. Ubiquiti documents that this model logs
blocked flows only. It never records allowed connections, so the router
API cannot answer "where did each device call". The API does answer
"which applications did each device use, and how much".

Allowed traffic is available only as a NetFlow (IPFIX) stream that the
router pushes to a collector. It is not stored on the router, so
whatever the PC does not receive is lost.

## What the router provides

| Data | Source | Status | Limits |
|---|---|---|---|
| Devices | GET `/v2/api/site/{site}/clients/active` and `/clients/history` | Verified: 8 active, 12 known | None found |
| App usage per device | GET `/v2/api/site/{site}/traffic?start=&end=` | Verified: 9 devices, 72 apps | One total per device per app per queried window. Apps are numeric |
| App and category names | GET `/integration/v1/dpi/applications`, `/dpi/categories` | Verified: 2,127 apps, 35 categories, 72 of 72 resolved | Key is category x 65536 + application |
| Blocked flows | POST `/v2/api/site/{site}/traffic-flows` | Verified: 4,220 flows, paging and time filters work | Router keeps about 10,000. About 700 a day now, so about 14 days |
| Allowed flows | Same endpoint | Verified absent: 0 of 4,220 | Not recorded on this model |
| Allowed traffic stream | NetFlow (IPFIX v10) to a UDP collector | Setting exists, sampling can be switched off. Content untested | Push only, no history, IP addresses only |
| Syslog export | Activity Logging | Not usable | Ubiquiti: traffic logs "in a future release" |

Not yet verified: whether the app usage endpoint answers hour-sized
windows, and how far back. The router's own retention settings say
5-minute data is kept 24 hours, hourly data 168 hours, daily data
2,160 hours.

The `/v2/api` endpoints are internal and undocumented. A Network
update can change them without notice.

## Components

    PULL, on every dashboard open
    router API  ->  adapter (unifi)  ->  collector  --+
                                                      |
    PUSH, continuous, only if D1 = NetFlow            v
    router NetFlow  ->  listener  ----------------> SQLite
                                                      |
              +-----------------+---------------------+
              v                 v                     v
        survey rules        summaries        web server (127.0.0.1)
              |                 |                     |
            flags  ---------> report  --------> dashboard page
              |
        case builder  ->  local model  ->  analyses (advice only)

| Module | Responsibility | Status |
|---|---|---|
| `netdash/adapters/base.py` | Normalized records and capability flags | Built, needs the changes below |
| `netdash/adapters/unifi.py` | Translates UniFi responses to records | Probe built, `get_*` not built |
| `netdash/probe.py` | Read-only connection test | Built |
| `netdash/netflow_test.py` | Records and decodes a NetFlow sample | Built, test running |
| `netdash/store.py` | SQLite schema, idempotent writes, queries | Planned |
| `netdash/collector.py` | Sync from the last cursor, per source | Planned |
| `netdash/netflow.py` | Listener that writes Flow records | Planned, only if D1 = NetFlow |
| `netdash/survey/` | Rules that produce flags, since-last-open report | Planned |
| `netdash/summaries.py` | Template sentences per device | Planned |
| `netdash/llm/` | Local model client, case builder, answer checks | Planned |
| `netdash/web/` | Local server, JSON endpoints, the page | Planned |

The core (store, collector, survey, web) sees only the records in
`base.py`. NetFlow is a vendor-neutral standard, so the listener
belongs to the core and not to the UniFi adapter.

## Data model

| Table | Key | Holds | Written by |
|---|---|---|---|
| `devices` | mac | name, vendor, kind, link, first and last seen | collector |
| `apps` | app_key | app name, category name | collector |
| `app_usage` | mac, app_key, window_start | bytes up, bytes down, active seconds, window_end | collector |
| `flows` | flow_id | time, device mac, remote ip, remote host, port, protocol, service, country, bytes, direction, action, policy, count, source | collector, listener |
| `destinations` | host or ip | first seen, marking, note | listener, owner |
| `sessions` | id | when the dashboard was opened | web server |
| `flags` | id | rule, severity, device, subject, window, explanation | survey |
| `analyses` | flag id, prompt version | model name, answer | llm |
| `known_destinations` | pattern | operator, purpose | See D4 |
| `sync_state` | source | cursor, Network version last seen | collector |

`flows.source` is `api` or `netflow`. `flows.flow_id` is the router's
own id for API flows and a hash of the record for NetFlow.

## How a sync works

Every write is keyed, so running a sync twice adds nothing.

| Source | Window | Paging | Key |
|---|---|---|---|
| Devices | Current state | None | mac |
| App names | Whole catalog, refreshed when the Network version changes | 200 per page | app_key |
| App usage | Closed hours from the cursor to the last full hour (unverified, see above) | None | mac, app_key, window_start |
| Blocked flows | From cursor minus 5 minutes to now | 200 per page | flow_id |

A 500-row flow page timed out once at 20 seconds, so pages are 200 and
the timeout is 60 seconds.

How long the dashboard can stay closed without losing data:

| Data | Survives a gap of | Then |
|---|---|---|
| Blocked flows | About 14 days at the current rate | Oldest flows are gone |
| App usage, hourly | 7 days (router setting, unverified) | Daily resolution only |
| App usage, daily | 90 days (router setting, unverified) | Gone |
| NetFlow | Nothing | Lost whenever the listener is not running |

## Changes the adapter contract needs

| Record | Change | Why |
|---|---|---|
| `Flow` | Add `flow_id`, `policy`, `count` | Idempotent ingest, blocked reason, router pre-aggregates repeats |
| `Flow` | `dest_*` fields mean the remote side in both directions | The router puts the device in `destination` for inbound flows |
| `AppUsage` | Add `activity_seconds`; `app` and `category` carry names | The core must never see router-specific numbers |
| Capabilities | `CAP_FLOWS` means allowed destinations; the UDR7 declares `CAP_DEVICES`, `CAP_APP_USAGE`, `CAP_BLOCKED`, `CAP_BACKFILL` | The dashboard hides what a router cannot feed |

## Process model

- `Open Dashboard.bat` starts the web server on 127.0.0.1, runs a
  sync, and opens the browser. Nothing runs when it is closed.
- If D1 = NetFlow, the listener must run whenever the PC is on, as a
  scheduled task at logon. When the PC is off, that traffic is lost.

## Security and privacy

- The API key lives in `config.json`; history lives in `data/`. Both
  are gitignored. Nothing is sent off the PC.
- The key belongs to an admin account, so the router would accept
  writes. The code sends GET requests and one search POST
  (`traffic-flows`), nothing else.
- TLS verification toward the router is off by default (self-signed
  certificate, LAN only).
- The web server binds 127.0.0.1 and has no login.
- The NetFlow listener binds UDP 2055 on all interfaces. It must
  accept datagrams from the router's address only. The PC's Wi-Fi is
  on the Public firewall profile, so an inbound allow rule is needed.
- The model advises. Case content is declared as data in the prompt,
  and no model output triggers an action.

## Known limits

- No hostnames. The API has none for allowed traffic and NetFlow
  carries IP addresses. A DNS source would be needed.
- 4,184 of the 4,220 blocked flows are "Block Invalid Traffic", stray
  packets from closed connections. They are stored and tagged as noise.
- The PC's address (192.168.1.197) is assigned by DHCP. NetFlow needs
  it fixed on the router.
- The router is 6 days old, so every baseline starts on 2026-11-10.
