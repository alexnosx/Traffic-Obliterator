"""The daily report: what it says about yesterday, and when it runs.
Everything uses an invented household and a temporary data folder."""
import datetime
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from netdash import collector, daily, store, survey
from netdash.adapters.base import (CAP_APP_USAGE, CAP_BLOCKED, CAP_DEVICES, AppUsage, Device,
                                   Flow, RouterAdapter)
from netdash.web import server

HOUR = 3600 * 1000
MB = 1000 * 1000
TODAY = datetime.date(2026, 12, 28)
YESTERDAY = TODAY - datetime.timedelta(1)
HOME = "02:00:00:00:00:01"
RULE = "Block smart TV"


def at(day, hour, minute=0):
    return int(datetime.datetime.combine(day, datetime.time(hour, minute)).timestamp() * 1000)


def clock(hour, minute=0):
    return datetime.datetime.combine(TODAY, datetime.time(hour, minute))


class Household(RouterAdapter):
    """Two weeks of quiet history up to 11:00 today. Tests add events."""
    name = label = "household"
    capabilities = frozenset({CAP_DEVICES, CAP_APP_USAGE, CAP_BLOCKED})
    routine_policies = frozenset({"Block Invalid Traffic"})

    def __init__(self):
        super().__init__({})
        self.calls = 0
        self.error = None
        self.devices = [Device(mac="aa:01", name="TV"), Device(mac="aa:02", name="Laptop")]
        self.extra = []
        self.flows = []

    def probe(self):
        raise NotImplementedError

    def get_devices(self):
        self.calls += 1
        if self.error:
            raise RuntimeError(self.error)
        return self.devices

    def get_app_usage(self, since_ms, until_ms):
        rows = [usage(mac, app, since_ms, up=MB, down=10 * MB)
                for mac, app in (("aa:01", "Netflix"), ("aa:02", "Chrome"))]
        return rows + [u for u in self.extra if since_ms <= u.start_ms < until_ms]

    def get_flows(self, since_ms, until_ms):
        return [f for f in self.flows if since_ms <= f.ts_ms < until_ms]


def usage(mac, app, start, up=0, down=0):
    return AppUsage(device_mac=mac, app_key="key-" + app, app=app, category="Category",
                    bytes_up=up, bytes_down=down, start_ms=start, end_ms=start + HOUR)


def block(flow_id, ts, count, policy=RULE):
    return Flow(flow_id=flow_id, ts_ms=ts, device_mac="aa:01", dest_ip="203.0.113.5",
                action="blocked", policy=policy, count=count)


class DailyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.adapter = Household()
        self.address = HOME
        self.sent = []
        self.seed_history()
        (self.data / "daily.json").write_text(json.dumps({"home": HOME}), encoding="utf-8")
        for patch in (
                mock.patch.object(daily, "DATA_DIR", self.data),
                mock.patch.object(daily, "load_config",
                                  lambda: {"router": {"host": "https://192.0.2.1"}}),
                mock.patch.object(daily, "load_adapter", lambda router: self.adapter),
                mock.patch.object(daily.windows, "hardware_address", lambda host: self.address),
                mock.patch.object(daily.windows, "notify",
                                  lambda title, text, page: self.sent.append((title, text, page))),
                mock.patch.object(daily, "dashboard_is_running", lambda: False)):
            patch.start()
            self.addCleanup(patch.stop)

    def seed_history(self):
        """What earlier syncs stored, before the 7 days the router keeps."""
        db = store.open_db(self.data / "netdash.db")
        first = at(TODAY - datetime.timedelta(14), 0)
        with db:
            store.upsert_devices(db, self.adapter.devices, first)
            for hour in range(first, at(TODAY - datetime.timedelta(6), 0), HOUR):
                store.upsert_app_usage(db, self.adapter.get_app_usage(hour, hour + HOUR), first)
                store.mark_hour_synced(db, hour)
        db.close()

    def run_at(self, hour, minute=0):
        return daily.run(clock(hour, minute))

    def page(self):
        return (self.data / "report.html").read_text(encoding="utf-8")


class WhatItSaysTest(DailyTest):
    def test_an_upload_names_the_app_behind_it(self):
        self.adapter.extra = [usage("aa:02", "Google Drive", at(YESTERDAY, 15), up=2900 * MB),
                              usage("aa:02", "Chrome", at(YESTERDAY, 16), up=200 * MB)]
        self.run_at(11)
        self.assertIn("Laptop uploaded 3.1 GB<", self.page())
        self.assertIn("Usual is 24 MB a day", self.page())
        self.assertIn("Mostly Google Drive, 2.9 GB.", self.page())

    def test_a_device_that_joined_yesterday_is_reported_though_found_today(self):
        self.adapter.devices.append(Device(mac="aa:03", name="Tablet", vendor="Samsung",
                                           first_seen_ms=at(YESTERDAY, 19, 42)))
        self.run_at(11)
        self.assertIn("New device: Tablet", self.page())
        self.assertIn("Joined at 19:42.", self.page())
        self.assertEqual(len(self.sent), 1)

    def test_a_device_that_joined_today_waits_for_tomorrow(self):
        self.adapter.devices.append(Device(mac="aa:03", name="Tablet",
                                           first_seen_ms=at(TODAY, 9)))
        self.run_at(11)
        self.assertNotIn("Tablet", self.page())
        self.assertEqual(self.sent, [])
        daily.run(clock(11) + datetime.timedelta(1))
        self.assertIn("New device: Tablet", self.page())
        self.assertEqual(len(self.sent), 1)

    def test_a_device_without_a_first_seen_time_is_still_reported_once(self):
        self.adapter.devices.append(Device(mac="aa:03", name="Tablet"))
        self.run_at(11)
        self.assertEqual(self.sent, [])
        daily.run(clock(11) + datetime.timedelta(1))
        self.assertIn("New device: Tablet", self.page())

    def test_only_first_uses_from_yesterday_are_reported(self):
        self.adapter.extra = [
            usage("aa:01", "Zoom", at(YESTERDAY, 14), down=5 * MB),
            usage("aa:01", "Steam", at(TODAY, 9), down=5 * MB),
            usage("aa:01", "Vimeo", at(YESTERDAY - datetime.timedelta(1), 9), down=5 * MB)]
        self.run_at(11)
        self.assertIn("TV used Zoom for the first time", self.page())
        self.assertIn("At 14:00.", self.page())
        self.assertNotIn("Steam", self.page())
        self.assertNotIn("Vimeo", self.page())

    def test_own_rule_blocks_are_listed_but_never_cause_a_report_alone(self):
        self.adapter.flows = [block("f1", at(YESTERDAY, 20), 40)]
        self.run_at(11)
        self.assertEqual(self.sent, [])
        self.assertIn("TV was blocked by your rule Block smart TV", self.page())
        self.assertIn("40 times", self.page())

    def test_own_rule_blocks_count_in_a_report_that_has_other_news(self):
        self.adapter.flows = [block("f1", at(YESTERDAY, 20), 40)]
        self.adapter.extra = [usage("aa:01", "Zoom", at(YESTERDAY, 14), down=5 * MB)]
        self.run_at(11)
        self.assertIn("2 things to mention", self.sent[0][1])

    def test_totals_cover_yesterday_only(self):
        self.adapter.extra = [usage("aa:01", "Netflix", at(TODAY, 9), down=9000 * MB)]
        self.run_at(11)
        self.assertIn("480 MB down, 48 MB up, 2 devices. All 24 hours were read.", self.page())

    def test_an_upload_flagged_during_the_day_is_dropped_if_the_whole_day_was_normal(self):
        """The dashboard synced at 15:00, before an evening of downloads."""
        self.adapter.extra = [usage("aa:01", "Netflix", at(YESTERDAY, 13), up=200 * MB)]
        db = store.open_db(self.data / "netdash.db")
        collector.sync(self.adapter, db, at(YESTERDAY, 15))
        self.assertEqual(db.execute("SELECT rule FROM flags").fetchall(), [("upload_spike",)])
        db.close()
        self.adapter.extra.append(usage("aa:01", "Netflix", at(YESTERDAY, 20), down=9000 * MB))
        self.run_at(11)
        self.assertNotIn("uploaded", self.page())
        self.assertEqual(self.sent, [])

    def test_a_name_from_the_network_cannot_put_code_in_the_page(self):
        self.adapter.devices.append(Device(mac="aa:03", name="<script>alert(1)</script>",
                                           vendor="<img src=x>",
                                           first_seen_ms=at(YESTERDAY, 12)))
        self.run_at(11)
        self.assertNotIn("<script", self.page())
        self.assertNotIn("<img", self.page())
        self.assertIn("&lt;script&gt;", self.page())
        self.assertIn("default-src 'none'", self.page())

    def test_the_notification_names_no_device_and_no_app(self):
        self.adapter.extra = [usage("aa:01", "Zoom", at(YESTERDAY, 14), down=5 * MB)]
        self.run_at(11)
        title, text, page = self.sent[0]
        self.assertEqual((title, text), ("Home network, yesterday",
                                         "1 thing to mention. Click to read."))
        self.assertEqual(page, self.data / "report.html")


class WhenItRunsTest(DailyTest):
    def setUp(self):
        super().setUp()
        self.adapter.extra = [usage("aa:01", "Zoom", at(YESTERDAY, 14), down=5 * MB)]

    def assertNothingHappened(self):
        self.assertEqual((self.adapter.calls, self.sent), (0, []))
        self.assertFalse((self.data / "report.html").exists())

    def test_nothing_happens_outside_the_hour(self):
        for hour, minute in ((8, 0), (10, 59), (12, 0), (23, 0)):
            with self.subTest(hour=hour):
                self.run_at(hour, minute)
                self.assertNothingHappened()

    def test_the_last_minute_still_counts(self):
        self.run_at(11, 59)
        self.assertEqual(len(self.sent), 1)

    def test_nothing_happens_on_another_network(self):
        for address in ("02:00:00:00:00:99", None):
            with self.subTest(address=address):
                self.address = address
                self.run_at(11)
                self.assertNothingHappened()

    def test_coming_home_within_the_hour_still_gives_the_report(self):
        self.address = None
        self.run_at(11)
        self.address = HOME
        self.run_at(11, 40)
        self.assertEqual(len(self.sent), 1)

    def test_one_report_a_day(self):
        self.run_at(11)
        self.run_at(11, 5)
        self.assertEqual((self.adapter.calls, len(self.sent)), (1, 1))

    def test_a_quiet_day_shows_nothing_and_is_done(self):
        self.adapter.extra = []
        self.run_at(11)
        self.run_at(11, 5)
        self.assertEqual((self.adapter.calls, self.sent), (1, []))

    def test_without_an_installation_nothing_is_read(self):
        (self.data / "daily.json").unlink()
        self.run_at(11)
        self.assertNothingHappened()


class FailureTest(DailyTest):
    def test_a_failure_is_told_once_and_a_later_run_recovers(self):
        self.adapter.extra = [usage("aa:01", "Zoom", at(YESTERDAY, 14), down=5 * MB)]
        self.adapter.error = "router said <b>no</b>"
        self.run_at(11)
        self.run_at(11, 5)
        self.assertEqual([text for _, text, _ in self.sent],
                         ["Yesterday could not be read. Click for details."])
        self.assertIn("router said &lt;b&gt;no&lt;/b&gt;", self.page())
        self.adapter.error = None
        self.run_at(11, 10)
        self.assertEqual(self.sent[-1][1], "1 thing to mention. Click to read.")
        self.assertNotIn("could not be read", self.page())

    def test_a_failure_yesterday_does_not_hide_one_today(self):
        self.adapter.error = "no answer"
        self.run_at(11)
        daily.run(clock(11) + datetime.timedelta(1))
        self.assertEqual(len(self.sent), 2)

    def test_a_config_that_stops_the_program_is_told_too(self):
        def broken():
            raise SystemExit("config.json is not valid JSON")
        with mock.patch.object(daily, "load_config", broken):
            self.run_at(11)
        self.assertIn("could not be read", self.sent[0][1])
        self.assertIn("config.json is not valid JSON", self.page())

    def test_a_router_that_is_not_trusted_is_told_and_not_read(self):
        def refuse():
            raise SystemExit("This is not the router you trusted.")
        self.adapter.ensure_trusted = refuse
        self.run_at(11)
        self.assertEqual(self.adapter.calls, 0)
        self.assertIn("could not be read", self.sent[0][1])
        self.assertIn("This is not the router you trusted.", self.page())

    def test_a_day_with_hours_missing_is_a_failure_not_a_quiet_day(self):
        with mock.patch.object(daily, "_sync", lambda db, router, now_ms: None):
            self.run_at(11)
        self.assertIn("could not be read", self.sent[0][1])
        self.assertIn("0 of 24 hours", self.page())
        self.assertNotIn("done", json.loads((self.data / "daily.json").read_text()))

    def test_a_write_that_is_cut_short_leaves_the_state_readable(self):
        self.adapter.extra = [usage("aa:01", "Zoom", at(YESTERDAY, 14), down=5 * MB)]
        with mock.patch.object(daily.os, "replace", side_effect=OSError("power lost")):
            self.assertRaises(OSError, self.run_at, 11)
        self.assertEqual(json.loads((self.data / "daily.json").read_text()), {"home": HOME})
        self.run_at(11, 5)
        self.assertIn("done", json.loads((self.data / "daily.json").read_text()))

    def test_a_sync_by_another_program_is_waited_for(self):
        """A dashboard in its first sync holds the database for longer
        than the 5 seconds SQLite waits by default."""
        other = store.open_db(self.data / "netdash.db")
        self.addCleanup(other.close)
        other.execute("INSERT INTO synced_hours VALUES (1)")  # its transaction is open
        release = threading.Timer(6, other.commit)
        release.start()
        self.addCleanup(release.join)
        self.run_at(11)
        self.assertEqual(self.sent, [])
        self.assertIn("Nothing to mention", self.page())

    def test_a_report_that_could_not_be_announced_is_tried_again(self):
        self.adapter.extra = [usage("aa:01", "Zoom", at(YESTERDAY, 14), down=5 * MB)]
        with mock.patch.object(daily.windows, "notify", side_effect=OSError("no notifications")):
            self.assertRaises(OSError, self.run_at, 11)
        self.run_at(11, 5)
        self.assertEqual(self.sent[-1][1], "1 thing to mention. Click to read.")


class OpenDashboardTest(DailyTest):
    """A real dashboard server on a free port, with the same database."""

    def setUp(self):
        super().setUp()
        self.adapter.extra = [usage("aa:01", "Zoom", at(YESTERDAY, 14), down=5 * MB)]
        db = store.open_db(self.data / "netdash.db")
        self.addCleanup(db.close)
        app = server.App(db, self.adapter)
        httpd = server.make_server(app, port=0)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.app = app
        for patch in (mock.patch.object(daily, "PORT", httpd.server_address[1]),
                      mock.patch.object(daily, "dashboard_is_running", lambda: True),
                      mock.patch.object(server.time, "time", lambda: clock(11).timestamp())):
            patch.start()
            self.addCleanup(patch.stop)

    def test_the_dashboard_does_the_sync(self):
        self.run_at(11)
        self.assertIsNotNone(self.app.last_sync)
        self.assertEqual(self.adapter.calls, 1)
        self.assertIn("TV used Zoom for the first time", self.page())
        self.assertEqual(len(self.sent), 1)

    def test_a_failed_sync_in_the_dashboard_is_a_failure(self):
        self.adapter.error = "no answer"
        self.run_at(11)
        self.assertIn("could not be read", self.sent[0][1])


if __name__ == "__main__":
    unittest.main()
