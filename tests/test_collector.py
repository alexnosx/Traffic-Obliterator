import contextlib
import io
import unittest

from netdash import collector, store
from netdash.adapters.base import (CAP_APP_USAGE, CAP_BLOCKED, CAP_DEVICES, AppUsage,
                                   Device, Flow, RouterAdapter, RouterError)

HOUR = 3600 * 1000
DAY = 24 * HOUR
NOW = 1000 * DAY + 5 * HOUR + 1234567      # not on an hour boundary
TOP = NOW // HOUR * HOUR                   # start of the current, unfinished hour


class FakeAdapter(RouterAdapter):
    """A router with one device, one app used every hour, and two blocked flows."""
    capabilities = frozenset({CAP_DEVICES, CAP_APP_USAGE, CAP_BLOCKED})

    def __init__(self):
        super().__init__({})
        self.usage_windows = []
        self.flow_ranges = []
        self.break_flows_after = None
        self.quiet_network = False
        self.break_usage_after = None

    def probe(self):
        return {}

    def get_devices(self):
        return [Device(mac="aa:aa", name="TV")]

    def get_app_usage(self, since_ms, until_ms):
        if self.break_usage_after is not None and \
                len(self.usage_windows) >= self.break_usage_after:
            raise RouterError("router stopped answering")
        self.usage_windows.append((since_ms, until_ms))
        if self.quiet_network:
            return []
        return [AppUsage(device_mac="aa:aa", app_key="app-1", app="Netflix",
                         bytes_down=100, start_ms=since_ms, end_ms=until_ms)]

    def get_flows(self, since_ms, until_ms):
        self.flow_ranges.append((since_ms, until_ms))
        for number in (1, 2):
            if self.break_flows_after is not None and number > self.break_flows_after:
                raise RouterError("router stopped answering")
            yield Flow(flow_id="flow-%d" % number, ts_ms=NOW - number, device_mac="aa:aa",
                       action="blocked")


class CollectorTest(unittest.TestCase):
    def setUp(self):
        self.db = store.open_db(":memory:")
        self.addCleanup(self.db.close)
        self.adapter = FakeAdapter()

    def test_first_sync_stores_devices_usage_and_flows(self):
        report = collector.sync(self.adapter, self.db, NOW)
        self.assertEqual({s: r["ok"] for s, r in report.items()},
                         {"devices": True, "app_usage": True, "flows": True, "flags": True})
        self.assertEqual(store.counts(self.db),
                         {"devices": 1, "apps": 1, "app_usage": 7 * 24, "flows": 2})

    def test_second_sync_right_after_the_first_adds_no_rows(self):
        collector.sync(self.adapter, self.db, NOW)
        before = store.counts(self.db)
        report = collector.sync(self.adapter, self.db, NOW + 1000)
        self.assertEqual(store.counts(self.db), before)
        self.assertEqual([r["added"] for r in report.values()], [0, 0, 0, 0])

    def test_first_sync_reads_seven_days_of_closed_hours(self):
        collector.sync(self.adapter, self.db, NOW)
        windows = self.adapter.usage_windows
        self.assertEqual(windows[0], (TOP - 7 * DAY, TOP - 7 * DAY + HOUR))
        self.assertEqual(windows[-1], (TOP - HOUR, TOP))
        self.assertEqual(len(windows), 7 * 24)

    def test_first_sync_reads_all_the_flows_the_router_has(self):
        collector.sync(self.adapter, self.db, NOW)
        self.assertEqual(self.adapter.flow_ranges, [(0, NOW)])

    def test_sync_soon_after_the_last_rereads_a_full_day(self):
        collector.sync(self.adapter, self.db, NOW - HOUR)
        self.adapter.usage_windows.clear()
        self.adapter.flow_ranges.clear()
        collector.sync(self.adapter, self.db, NOW)
        self.assertEqual(self.adapter.usage_windows[0][0], TOP - DAY)
        self.assertEqual(len(self.adapter.usage_windows), 24)
        self.assertEqual(self.adapter.flow_ranges, [(NOW - DAY, NOW)])

    def test_sync_after_a_three_day_gap_reads_the_whole_gap(self):
        last = NOW - 3 * DAY
        collector.sync(self.adapter, self.db, last)
        self.adapter.usage_windows.clear()
        self.adapter.flow_ranges.clear()
        collector.sync(self.adapter, self.db, NOW)
        self.assertEqual(self.adapter.flow_ranges, [(last, NOW)])
        self.assertEqual(self.adapter.usage_windows[0][0], last // HOUR * HOUR)

    def test_usage_never_reaches_back_more_than_seven_days(self):
        collector.sync(self.adapter, self.db, NOW - 30 * DAY)
        self.adapter.usage_windows.clear()
        collector.sync(self.adapter, self.db, NOW)
        self.assertEqual(self.adapter.usage_windows[0][0], TOP - 7 * DAY)

    def test_the_unfinished_hour_is_not_stored(self):
        collector.sync(self.adapter, self.db, NOW)
        latest = self.db.execute("SELECT MAX(window_end_ms) FROM app_usage").fetchone()[0]
        self.assertEqual(latest, TOP)

    def test_a_source_that_fails_midway_stores_nothing(self):
        self.adapter.break_flows_after = 1
        report = collector.sync(self.adapter, self.db, NOW)
        self.assertFalse(report["flows"]["ok"])
        self.assertIn("router stopped answering", report["flows"]["error"])
        self.assertEqual(store.counts(self.db)["flows"], 0)

    def test_a_failed_source_does_not_move_its_last_good_sync(self):
        collector.sync(self.adapter, self.db, NOW - DAY)
        self.adapter.break_flows_after = 1
        collector.sync(self.adapter, self.db, NOW)
        self.assertEqual(store.last_good(self.db, "flows"), NOW - DAY)

    def test_other_sources_still_sync_when_one_fails(self):
        self.adapter.break_flows_after = 0
        report = collector.sync(self.adapter, self.db, NOW)
        self.assertTrue(report["devices"]["ok"] and report["app_usage"]["ok"])
        self.assertEqual(store.last_good(self.db, "devices"), NOW)
        self.assertEqual(store.counts(self.db)["app_usage"], 7 * 24)

    def test_an_hour_with_no_traffic_is_still_recorded_as_read(self):
        self.adapter.quiet_network = True
        collector.sync(self.adapter, self.db, NOW)
        self.assertEqual(store.counts(self.db)["app_usage"], 0)
        hours = store.synced_hours(self.db, TOP - 7 * DAY, TOP)
        self.assertEqual(len(hours), 7 * 24)
        self.assertEqual((min(hours), max(hours)), (TOP - 7 * DAY, TOP - HOUR))

    def test_hours_of_a_failed_usage_sync_are_not_recorded_as_read(self):
        self.adapter.break_usage_after = 3
        report = collector.sync(self.adapter, self.db, NOW)
        self.assertFalse(report["app_usage"]["ok"])
        self.assertEqual(store.synced_hours(self.db, 0, NOW), set())

    def test_a_source_the_router_cannot_feed_is_skipped(self):
        self.adapter.capabilities = frozenset({CAP_DEVICES})
        report = collector.sync(self.adapter, self.db, NOW)
        self.assertEqual(list(report), ["devices", "flags"])

    def test_the_rules_run_after_the_sources_and_report_new_flags(self):
        collector.sync(self.adapter, self.db, NOW)
        self.adapter.get_devices = lambda: [Device(mac="aa:aa", name="TV"),
                                            Device(mac="aa:bb", name="Watch")]
        report = collector.sync(self.adapter, self.db, NOW + 1000)
        self.assertEqual(report["flags"], {"ok": True, "added": 1})

    def test_a_failing_rule_run_is_reported_and_stores_no_flags(self):
        original = collector.survey.run

        def broken(*args):
            store.upsert_flag(self.db, dict(rule="x", mac="m", subject="s", day="d",
                                            severity="low", title="", detail="",
                                            event_ms=0), NOW)
            raise ValueError("rule failed")

        collector.survey.run = broken
        self.addCleanup(setattr, collector.survey, "run", original)
        report = collector.sync(self.adapter, self.db, NOW)
        self.assertFalse(report["flags"]["ok"])
        self.assertIn("rule failed", report["flags"]["error"])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM flags").fetchone()[0], 0)


class ProgressTest(unittest.TestCase):
    """A long catch-up tells the window how far it is."""

    def setUp(self):
        self.db = store.open_db(":memory:")
        self.addCleanup(self.db.close)
        self.adapter = FakeAdapter()
        self.lines = []

    def test_app_usage_counts_the_hours_done_out_of_all(self):
        collector.sync(self.adapter, self.db, NOW, self.lines.append)
        usage = [line for line in self.lines if line.startswith("App usage")]
        self.assertEqual(usage[0], "App usage: 0 of 168 hours")
        self.assertEqual(usage[-1], "App usage: 168 of 168 hours")
        self.assertEqual(len(usage), 169)

    def test_blocked_traffic_counts_what_was_read(self):
        self.adapter.get_flows = lambda since, until: (
            Flow(flow_id=str(n), ts_ms=NOW - n, device_mac="aa:aa", action="blocked")
            for n in range(1100))
        report = collector.sync(self.adapter, self.db, NOW, self.lines.append)
        self.assertEqual(report["flows"]["added"], 1100)
        blocked = [line for line in self.lines if line.startswith("Blocked traffic")]
        self.assertEqual(blocked[0], "Blocked traffic: 0 read")
        self.assertEqual(blocked[-1], "Blocked traffic: 1,000 read")

    def test_the_line_replaces_itself_and_can_be_cleared(self):
        class Window(io.StringIO):
            def isatty(self):
                return True

        with contextlib.redirect_stdout(Window()) as out:
            collector.show_progress("Blocked traffic: 1,000 read")
            collector.show_progress("")
            print("done")
        self.assertNotIn("\n", out.getvalue().replace("done\n", ""))
        # What is left on the line once every return to its start is played.
        screen = [" "] * 80
        for part in out.getvalue().rstrip("\n").split("\r"):
            screen[:len(part)] = part
        self.assertEqual("".join(screen).strip(), "done")

    def test_nothing_is_written_when_the_output_is_not_a_window(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            collector.show_progress("Blocked traffic: 1,000 read")
        self.assertEqual(out.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
