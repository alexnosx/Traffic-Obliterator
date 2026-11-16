# Codex review of PLAN.md and ARCHITECTURE.md

Reviewed `main` at `bd2395f38e8b9ef0e2a164bd535f5ec552c2f06f`: PLAN.md draft 2 and ARCHITECTURE.md draft 1, both dated 2026-11-16. The code under `netdash/` was read as context. The review did not run the probe or inspect the live capture.

Proceed with Phases 1 to 3 after tightening the sync contract and securing the admin key. Keep NetFlow off the critical path. The current 10-minute capture can establish that IPFIX arrives and show which fields are present. It cannot establish a D1 pass by itself.

## Findings in severity order

### 1. High. The API client does not authenticate the router by default

**Location:** ARCHITECTURE.md, Security and privacy.

The draft disables certificate verification on the LAN. `netdash/adapters/unifi.py` also accepts explicit HTTP. The client sends an admin key, so its read-only behavior does not limit what someone else could do with that key.

**Proposed change:** Require HTTPS and verify router identity with a trusted certificate or explicitly provisioned pin. Fail closed and prevent redirects from forwarding the key. Test whether a least-privileged key can read the required endpoints. If admin is necessary, use a dedicated revocable key and restrict access to the file or secret store. Test wrong identity and redirect handling before Phase 1 passes.

### 2. High. The current NetFlow test cannot establish a D1 pass

**Location:** PLAN.md, D1 criteria and Phase 0b. ARCHITECTURE.md, What the router provides.

The probe defines outbound IPv4 using a private-source filter. That subset cannot be the denominator for testing how often the local source is visible. A private IP is not a device identity, and a globally addressed IPv6 client can be local. The probe sums decoded delta counters without reconciling direction, observation point, export delay, or lost and undecoded records. The architecture also calls the export “IP addresses only” before its fields have been verified. Ubiquiti documents blocked-only flow history for the UDR7 and describes IPFIX export as sampled. Verify the actual behavior with sampling off. [Ubiquiti traffic logging documentation](https://help.ui.com/hc/en-us/articles/32201256219799-Traffic-Flows-and-Traffic-Logging-in-UniFi-Network)

**Proposed change:** Keep the four criteria and record pass, fail, or inconclusive for each.

| Criterion | What to measure and how to interpret the threshold |
| --- | --- |
| Device attribution | Generate known outbound contacts from representative devices and segments, including IPv6 if in use. Require each test client’s contacts to map correctly, with zero known misattributions. Report unattributed records and bytes over all eligible outbound export, including records with no usable local address. Treat 90% as a minimum for shipping a view labelled partial. |
| Export completeness | Compare upload and download separately with matched WAN counter deltas. Account for byte-counting layer, observation point, duplicate observation, counter semantics and delayed export. Check short connections alongside bulk transfers. Report sequence gaps and undecoded sets. Keep ±20% for initial screening and require repeatable results plus recovery of controlled contacts before adoption. A large transfer can make the byte check pass while short contacts are missing. |
| Router impact | Compare matched export-off and export-on runs under representative busy traffic. Record CPU, throughput, latency and loss. Keep 70% as a provisional sustained CPU ceiling with headroom. Set acceptable regressions before testing. Keep owner observation as a supplemental check. |
| Storage | Measure a representative full day using the actual schema and indexes. Account for peak WAL and raw capture files. Pair 500 MB/month with an explicit retention period and total disk cap. |

[IANA IPFIX field definitions](https://www.iana.org/assignments/ipfix)

### 3. High. Sync can advance despite incomplete history

**Location:** ARCHITECTURE.md, How a sync works. PLAN.md, Phase 1.

The cursor has no defined commit point. The five-minute flow overlap has no measured basis. The hourly path does not specify behavior for incomplete or revised buckets. A fixed time range does not stabilize page-number pagination if late records enter that range.

**Proposed change:** Give each source a durable watermark for the last interval fully scanned and committed. Freeze the upper bound per run and use deterministic sorting or stable pagination where supported. Advance only after the entire interval is committed. Define aligned UTC half-open buckets and re-fetch recent closed buckets until measured finalization lag is covered. Size the flow overlap from observed lateness. After a long gap, recover whatever the source still holds and mark unrecoverable ranges. Keep daily and hourly coverage distinct. Show missing data separately from confirmed zero. Treat 14 days of blocked flow history as an estimate based on current traffic.

### 4. High for Phase N. A content hash does not define IPFIX record identity

**Location:** ARCHITECTURE.md, Data model. PLAN.md, Phase N.

Distinct exports can have identical decoded values. The same export can normalize differently after device mapping changes. The sample decoder also scopes templates by template ID alone.

**Proposed change:** Namespace API IDs by source and site. Build the IPFIX identity from the exporter/session or persisted export epoch, observation domain, message sequence and data-record ordinal. Hash that identity if a single-column key helps. Keep device attribution separate. Use a reliable MAC or time-valid IP mapping, leaving ambiguous records unassigned. Handle template scope and refresh, exporter reset, reordering, sequence wrap and loss. Verify that replay adds nothing and distinct equal-looking records both survive. [RFC 7011](https://datatracker.ietf.org/doc/html/rfc7011)

### 5. Medium. The app usage key assumes a single resolution

**Location:** ARCHITECTURE.md, Data model and Changes the adapter contract needs.

An hourly and a daily row can share `(mac, app_key, window_start)`. The proposed `AppUsage` changes also fail to carry `app_key` through the adapter boundary. Display names can change or be shared.

**Proposed change:** Have the adapter emit a stable opaque app key, preserve distinct unknown IDs, and carry explicit bucket boundaries. Keep the proposed key for one aligned resolution. If daily and hourly rows coexist, add resolution to the unique key and define which rows win for each interval so totals cannot double count. Replace values on authoritative re-reads instead of accumulating them.

### 6. Medium. The report can hide changes after a failed or partial sync

**Location:** PLAN.md, Phase 3. ARCHITECTURE.md, Data model and Process model.

A browser open does not establish that the user received a complete report. Late records can have event times earlier than the previous open. A tab closing does not inherently stop the server.

**Proposed change:** Track the last successfully delivered report’s per-source baselines. Preserve a source’s baseline after failure and include late arrivals when the next successful report is built. Give flags stable identities so retries do not duplicate them. Define a single launcher instance and explicit shutdown or an idle timeout. Verify repeated launch, reload, partial sync and late arrival.

### 7. Medium. The UDP and HTTP listeners need explicit boundaries

**Location:** ARCHITECTURE.md, Security and privacy. PLAN.md, Phases 2 and N.

The test listener accepts any sender. The production listener proposes an IP filter but does not constrain the firewall rule. A source IP allowlist is not authentication. Loopback restricts network exposure, but local processes can connect and browser requests need their own checks.

**Proposed change:** Bind IPFIX to the intended LAN address and scope the Windows firewall rule to that address or interface, the router’s source address, and UDP 2055. Filter before parsing and bound parser work and storage. For HTTP, bind to loopback, validate `Host`, avoid permissive CORS and require a same-origin session with CSRF protection for actions such as sync, marking and analysis. Account login can be deferred for a single trusted Windows user with those controls. [Microsoft firewall rule documentation](https://learn.microsoft.com/en-us/powershell/module/netsecurity/new-netfirewallrule)

### 8. Medium. The gates and capability labels do not match the behavior they claim

**Location:** PLAN.md, Phases 0 through N and Open decisions. ARCHITECTURE.md, Adapter contract and Process model.

The probe declares `flows` available on a successful response even if all rows are blocked. The extended probe also makes “all 11” ambiguous. A task at logon cannot cover the interval between power-on and logon. D4 is due before Phase 4, but Phase N already needs a source for owner markings. The Phase 2 hourly timeline needs a daily fallback.

**Proposed change:** Record named probe checks and distinguish endpoint reachability from actual capabilities. Derive destination capability from the listener and coverage separately from the router adapter. Choose startup or post-logon coverage and test it. Separate owner-entered IP markings from evidence about who operates an IP in Phase 4. Leave unclassified destinations unknown. Render the verified resolution in the dashboard.

## Short answers to the eight review questions

1. **Contradictions.** Align probe flow labels with blocked-only API data, at-logon scheduling with actual coverage, D4 with Phase N, and the timeline with the daily fallback. Missing `get_*`, `flow_id`, `policy`, `count` and activity fields are documented implementation work.
2. **D1.** Keep attribution, completeness, router impact and storage. The current test answers field presence only. Define denominators, evidence and limits before interpreting numbers, and require sustained evidence for adoption.
3. **Data model.** Keep the app key for a single fixed resolution and add resolution if daily and hourly data coexist. Namespace source IDs and define IPFIX export-record identity before hashing it.
4. **Sync.** Advance per-source watermarks after complete commits. Verify adjacent hourly queries at multiple history ages against a combined query, measure the required overlap and expose any ranges the router can no longer supply.
5. **Gates.** Phase 0 needs named supporting checks and 0b a pass, fail or inconclusive result for every D1 criterion. Phase 1 needs replay, revision and interrupted-page recovery, matched UI filters, a small-volume tolerance for the 5% comparison and a definition of blocked rows versus summed `count`. Phase 2 should time first usable page separately from sync. Phase 3 should assert the expected report across the real 48-hour gap, with fixtures for larger gaps and failures. Phase N should verify startup, loss visibility and all four D1 criteria on sustained ingest. Phase 4 needs a written review rubric and checks for invalid evidence and an unavailable model. Phase 5 can remain a backlog.
6. **Security.** Require verified router TLS in Phase 1, scope and bound UDP in Phase N, and use loopback with browser request controls in Phase 2.
7. **Scope cuts.** Defer generic volume and usual-hours anomaly rules. Keep the verified activity timeline, upload flag, new devices and apps, meaningful blocks and template summaries. Even if NetFlow passes, defer country, unusual-port and hostname enrichment.
8. **Missing risks.** Add silent partial sync and upstream revisions, DHCP and MAC identity churn, IPFIX template refresh and missed data during restart or sleep, stale labels on shared or reassigned IPs, exposure through backups and logs, and SQLite disk exhaustion or concurrent writer failures. Give each a visible degraded state or a recovery path.
