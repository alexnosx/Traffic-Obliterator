"""Collector: one sync run.

1. A run fixes "now" once and uses it as the upper bound of every query.
2. It reads everything since the last good sync, and at least the last day.
3. Rows are keyed, so reading a row again replaces it.
4. Each source is written in one transaction. Its last good sync time
   moves only when that transaction commits.

Run: python -m netdash.collector
"""
from __future__ import annotations

import sys
import time
from typing import Optional

from . import store, survey
from .adapters import load_adapter
from .adapters.base import (CAP_APP_USAGE, CAP_BLOCKED, CAP_CONNECTIONS, CAP_DEVICE_TRAFFIC,
                            CAP_DEVICES, CAP_DHCP_LEASES, CAP_FLOWS)
from .config import DATA_DIR, load_config

HOUR = 3600 * 1000
DAY = 24 * HOUR
USAGE_REACH = 7 * DAY  # the router keeps hourly usage this long


def _since(last_good: Optional[int], now_ms: int) -> int:
    return 0 if last_good is None else min(last_good, now_ms - DAY)


def _devices(adapter, db, now_ms, last_good):
    store.upsert_devices(db, adapter.get_devices(), now_ms)


def _dhcp_leases(adapter, db, now_ms, last_good):
    leases = adapter.get_dhcp_leases()
    store.replace_dhcp_leases(db, leases)
    return len(leases)


def _device_traffic(adapter, db, now_ms, last_good):
    traffic = adapter.get_device_traffic()
    store.replace_device_traffic(db, traffic)
    return len(traffic)


def _connections(adapter, db, now_ms, last_good):
    connections = adapter.get_connections()
    store.replace_connections(db, connections)
    return len(connections)


def _app_usage(adapter, db, now_ms, last_good):
    top = now_ms // HOUR * HOUR  # the hour still in progress is not read
    start = max(_since(last_good, now_ms), top - USAGE_REACH) // HOUR * HOUR
    for hour in range(start, top, HOUR):
        store.upsert_app_usage(db, adapter.get_app_usage(hour, hour + HOUR), now_ms)
        store.mark_hour_synced(db, hour)


def _flows(adapter, db, now_ms, last_good):
    store.upsert_flows(db, adapter.get_flows(_since(last_good, now_ms), now_ms), now_ms)


SOURCES = (
    ("devices", {CAP_DEVICES}, _devices),
    ("dhcp_leases", {CAP_DHCP_LEASES}, _dhcp_leases),
    ("device_traffic", {CAP_DEVICE_TRAFFIC}, _device_traffic),
    ("connections", {CAP_CONNECTIONS}, _connections),
    ("app_usage", {CAP_APP_USAGE}, _app_usage),
    ("flows", {CAP_FLOWS, CAP_BLOCKED}, _flows),
)


def sync(adapter, db, now_ms: Optional[int] = None) -> dict:
    now_ms = now_ms or int(time.time() * 1000)
    report = {}
    for source, capabilities, read in SOURCES:
        if not capabilities & adapter.capabilities:
            continue
        before = sum(store.counts(db).values())
        try:
            with db:  # one transaction: all of this source, or none of it
                count = read(adapter, db, now_ms, store.last_good(db, source))
                store.set_last_good(db, source, now_ms)
        except Exception as exc:
            report[source] = {"ok": False, "added": 0,
                              "error": "%s: %s" % (type(exc).__name__, exc)}
        else:
            report[source] = {"ok": True,
                              "added": sum(store.counts(db).values()) - before}
            if source == CAP_DHCP_LEASES:
                report[source]["leases_read"] = count
            elif source == CAP_DEVICE_TRAFFIC:
                report[source]["totals_read"] = count
            elif source == CAP_CONNECTIONS:
                report[source]["connections_read"] = count
    # The rules run on whatever is stored, after every sync.
    if not adapter.capabilities & {CAP_DEVICES, CAP_APP_USAGE, CAP_BLOCKED, CAP_FLOWS}:
        return report
    try:
        with db:
            added = survey.run(db, now_ms, adapter.routine_policies)
    except Exception as exc:
        report["flags"] = {"ok": False, "added": 0,
                           "error": "%s: %s" % (type(exc).__name__, exc)}
    else:
        report["flags"] = {"ok": True, "added": added}
    return report


def describe(report: dict) -> list:
    """A sync report as lines for the console."""
    lines = []
    for source, result in report.items():
        if not result["ok"]:
            status = "FAILED  %s" % result["error"]
        elif "leases_read" in result:
            status = "%d leases read" % result["leases_read"]
        elif "totals_read" in result:
            status = "%d traffic totals read" % result["totals_read"]
        elif "connections_read" in result:
            status = "%d connections read" % result["connections_read"]
        else:
            status = "%d rows added" % result["added"]
        lines.append("  %-14s %s" % (source, status))
    return lines


def main() -> int:
    adapter = load_adapter(load_config()["router"])
    DATA_DIR.mkdir(exist_ok=True)
    db = store.open_db(DATA_DIR / adapter.database_name)
    started = time.time()
    report = sync(adapter, db)
    for line in describe(report):
        print(line)
    print("  %-12s %s" % ("stored now", store.counts(db)))
    print("  %-12s %.0f seconds" % ("took", time.time() - started))
    db.close()
    return 0 if all(result["ok"] for result in report.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
