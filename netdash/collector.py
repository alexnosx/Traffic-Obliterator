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
from typing import Callable, Optional

from . import store, survey
from .adapters import load_adapter
from .adapters.base import CAP_APP_USAGE, CAP_BLOCKED, CAP_DEVICES, CAP_FLOWS, WrongRouter
from .config import DATA_DIR, load_config

HOUR = 3600 * 1000
DAY = 24 * HOUR
USAGE_REACH = 7 * DAY  # the router keeps hourly usage this long


def _since(last_good: Optional[int], now_ms: int) -> int:
    return 0 if last_good is None else min(last_good, now_ms - DAY)


def _devices(adapter, db, now_ms, last_good, progress):
    store.upsert_devices(db, adapter.get_devices(), now_ms)


def _app_usage(adapter, db, now_ms, last_good, progress):
    top = now_ms // HOUR * HOUR  # the hour still in progress is not read
    start = max(_since(last_good, now_ms), top - USAGE_REACH) // HOUR * HOUR
    hours = range(start, top, HOUR)
    progress("App usage: 0 of %d hours" % len(hours))
    for done, hour in enumerate(hours, 1):
        store.upsert_app_usage(db, adapter.get_app_usage(hour, hour + HOUR), now_ms)
        store.mark_hour_synced(db, hour)
        progress("App usage: %d of %d hours" % (done, len(hours)))


def _flows(adapter, db, now_ms, last_good, progress):
    def counted(flows):
        # The router does not say how many there will be.
        progress("Blocked traffic: 0 read")
        for done, flow in enumerate(flows, 1):
            yield flow
            if done % 200 == 0:
                progress("Blocked traffic: {:,} read".format(done))

    store.upsert_flows(db, counted(adapter.get_flows(_since(last_good, now_ms), now_ms)), now_ms)


SOURCES = (
    ("devices", {CAP_DEVICES}, _devices),
    ("app_usage", {CAP_APP_USAGE}, _app_usage),
    ("flows", {CAP_FLOWS, CAP_BLOCKED}, _flows),
)


def show_progress(text: str) -> None:
    """One line in the console window that replaces itself. An empty text
    clears it. Nothing is written to a file or a pipe."""
    if sys.stdout is not None and sys.stdout.isatty():
        sys.stdout.write("\r%-50s\r" % ("  " + text if text else ""))
        sys.stdout.flush()


def sync(adapter, db, now_ms: Optional[int] = None,
         progress: Callable[[str], None] = lambda text: None) -> dict:
    now_ms = now_ms or int(time.time() * 1000)
    report = {}
    for source, capabilities, read in SOURCES:
        if not capabilities & adapter.capabilities:
            continue
        before = sum(store.counts(db).values())
        try:
            with db:  # one transaction: all of this source, or none of it
                read(adapter, db, now_ms, store.last_good(db, source), progress)
                store.set_last_good(db, source, now_ms)
        except WrongRouter as exc:
            # Another device answers at the router's address. Nothing else
            # is asked of it, and the user gets the reason once.
            report["router"] = {"ok": False, "added": 0, "error": str(exc)}
            return report
        except Exception as exc:
            report[source] = {"ok": False, "added": 0,
                              "error": "%s: %s" % (type(exc).__name__, exc)}
        else:
            report[source] = {"ok": True,
                              "added": sum(store.counts(db).values()) - before}
    # The rules run on whatever is stored, after every sync.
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
    return ["  %-12s %s" % (source, "%d rows added" % result["added"] if result["ok"]
                            else "FAILED  %s" % result["error"])
            for source, result in report.items()]


def main() -> int:
    adapter = load_adapter(load_config()["router"])
    adapter.ensure_trusted()
    DATA_DIR.mkdir(exist_ok=True)
    db = store.open_db(DATA_DIR / "netdash.db")
    started = time.time()
    report = sync(adapter, db, progress=show_progress)
    show_progress("")
    for line in describe(report):
        print(line)
    print("  %-12s %s" % ("stored now", store.counts(db)))
    print("  %-12s %.0f seconds" % ("took", time.time() - started))
    db.close()
    return 0 if all(result["ok"] for result in report.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
