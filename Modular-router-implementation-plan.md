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

## When a second router is available

Qualify the actual firmware, local read interface and account permissions. The TP-Link NX510v (EU1) V1 is a candidate. Determine how credentials would be handled if the interface requires an admin login. Check the Python prerequisite on the friend’s PC before sharing the Windows launcher.

Before offering a dashboard on that household’s data, address the display differences described below. For a complete current-client snapshot, reconcile departures only after a successful full read. Label local discovery times as first observed by the dashboard. Hide panels and summaries whose inputs are unavailable. Choose traffic-counter and history support from actual measurements and the friend’s interests at that stage.
