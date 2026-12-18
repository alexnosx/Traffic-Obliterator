# Router-family intake implementation plan

Approved plan, 2026-11-30. Reviewed against `89effc0`. The router-family boundary implementation landed in [d3ee7d4](https://github.com/alexnosx/Traffic-Obliterator/commit/d3ee7d4).

## Decision

Alex wants to prepare the input and API boundary now. UniFi is the working family and Alex is the current operator. The next router model and the friend’s desired features can be established later.

## Changes to make

1. **Let the selected family validate its credentials.** In `netdash/config.py`, validate the JSON configuration and its `router` object. Pass the settings to the existing registry, which already selects the adapter and handles unknown families. Move the missing, empty and placeholder API-key check to `UniFiAdapter.__init__` before the key is used. Keep Alex’s configuration format and actionable error. Each future adapter owns its authentication and read calls.

2. **Give the connection test a small, documented report contract.** In `RouterAdapter.probe`, document the required overall reachability result and the capability verdicts the adapter actually tested. Allow optional checks, counts, diagnostics and findings. In `netdash/probe.py`, display the supplied verdicts: an explicit false is unavailable; an omitted verdict has no line. Render a failed check even when it has no HTTP status. Preserve UniFi’s existing detailed output. An adapter’s returned diagnostics must be safe to print and save: the command writes the complete report to disk. Omit the credential-specific reassurance from the shared footer.

The existing collector already skips undeclared sources and commits each successful source with its cursor. A failed source is reported and the next sync resumes from its last successful cursor. The collector’s seven-day hourly usage assumption can be revisited when another family supplies usage with different semantics.

## Proof and handoff

- Register a devices-only adapter in the test registry. Give it settings without an API key and a probe with only the devices verdict. Exercise the normal config loader, probe command and sync. Check the printed and saved result, the devices stored in SQLite, and that unsupported reads were never called. Use a synthetic credential marker to check it stays out of output and the saved report.
- Verify that an absent, empty or placeholder UniFi key still produces the actionable setup message through normal adapter selection. Run the existing offline suite for collector transactions and UniFi behavior. Alex’s ordinary dashboard open and sync is the live regression check.
- Update the existing **Supporting another router** section in the README with the tested extension path: register the family, validate its own settings, declare capabilities, implement its reads and probe, and add a sanitized fixture. Correct the current claim that dashboard sections are already hidden automatically.

The milestone ends when the test family can load, probe and sync without family-specific branches in shared code, and UniFi passes its regression checks.

## Follow-up: OpenWrt adapter

- [ ] After the main implementation is complete, qualify and implement the OpenWrt adapter on the ASUS TUF-AX6000. The unit currently runs OpenWrt `23.05.5 r24106-10cc5fcd00`.

The `codex/openwrt-qualification` branch has a registered OpenWrt adapter
and a dashboard view for its last successful DHCP snapshot. Configuration
and launch steps are in the [README](README.md#openwrt-pilot-on-the-asus-tuf-ax6000).
The remaining gate is to run the connection test and dashboard on the
actual unit, compare the lease list with LuCI, and verify that a refresh
reflects a change in the router's lease list.

Alex chose a traffic total per device as the next view. The adapter reads
it from `nlbwmon` through `/cgi-bin/cgi-exec`, as LuCI's own page does.
On 2026-12-18 Alex confirmed that the dashboard displays traffic from the
actual unit. Its remaining gate is to compare the totals with LuCI. Usage over
time and live connections wait for a separate decision.

The first step is a read-only probe over the router's existing LAN HTTPS connection. Run this from the project folder while connected to the ASUS LAN:

```powershell
python -m netdash.openwrt_probe https://ROUTER_HOST --username ROUTER_USER
```

Use the host name that matches the router's certificate. For a locally issued certificate, pass the trusted PEM file with `--ca-file`. For a self-signed certificate, pass its SHA-256 fingerprint with `--cert-sha256`. The probe prompts for the password and prints the firmware, DHCP lease counts and WAN counters or the error for each read. Run it twice around one known transfer and compare with LuCI. DHCP lease counts are not live presence or a unique device count.

Check the router's operating mode, local read permissions, and authenticated `ubus` access over the LAN. Verify the client inventory and WAN byte counters against LuCI. Check whether `nlbwmon` and firewall logging already provide per-device usage and blocked events. Implement only the sources verified on the unit. Treat port-based protocol labels separately from application usage. Validate the adapter on a supported OpenWrt release before routine use, since the [23.05 series has reached end of support](https://lists.openwrt.org/pipermail/openwrt-announce/2025-August/000070.html).

Before offering the dashboard on that household’s data, reconcile departures only after a successful full client snapshot. Treat devices first seen during the first 7 days as part of the baseline, so the first snapshot does not flag every absent device as new. Label local discovery times as first observed by the dashboard. Hide panels and summaries whose inputs are unavailable. Confirm the Python prerequisite before sharing the Windows launcher.
