import unittest

from netdash import store
from netdash.adapters.base import AppUsage, Device, Flow
from netdash.web import queries

HOUR = 3600 * 1000
DAY = 24 * HOUR
NOW = 1000 * DAY + 5 * HOUR + 1234567
TOP = NOW // HOUR * HOUR
NOISE = frozenset({"Block Invalid Traffic"})


def usage(mac, app, hours_ago, down, up=0, seconds=0, category="Streaming"):
    start = TOP - hours_ago * HOUR
    return AppUsage(device_mac=mac, app_key="key-" + app, app=app, category=category,
                    bytes_down=down, bytes_up=up, activity_seconds=seconds,
                    start_ms=start, end_ms=start + HOUR)


def flow(flow_id, mac, minutes_ago, policy, **changes):
    values = dict(flow_id=flow_id, ts_ms=NOW - minutes_ago * 60000, device_mac=mac,
                  dest_ip="203.0.113.5", dest_port=443, protocol="tcp", country="DE",
                  direction="out", action="blocked", policy=policy, count=1)
    values.update(changes)
    return Flow(**values)


class QueriesTest(unittest.TestCase):
    def setUp(self):
        self.db = store.open_db(":memory:")
        self.addCleanup(self.db.close)
        store.upsert_devices(self.db, [
            Device(mac="aa:01", name="TV", kind="Smart TV", online=True),
            Device(mac="aa:02", name="Laptop", online=True),
            Device(mac="aa:03", name="Old printer", online=False)], NOW)
        store.upsert_app_usage(self.db, [
            usage("aa:01", "Netflix", 1, down=500, up=50, seconds=60),
            usage("aa:01", "Netflix", 2, down=300),
            usage("aa:01", "YouTube", 30, down=100),          # yesterday, inside the week
            usage("aa:02", "Teams", 1, down=900, up=100, category="VoIP"),
            usage("aa:02", "Teams", 8 * 24, down=7777, category="VoIP"),   # older than the week
        ], NOW)
        for hours_ago in (1, 2, 3, 30):
            store.mark_hour_synced(self.db, TOP - hours_ago * HOUR)
        store.upsert_flows(self.db, [
            flow("f1", "aa:01", 10, "Block Invalid Traffic"),
            flow("f2", "aa:01", 20, "Block Invalid Traffic"),
            flow("f3", "aa:02", 30, "Block All Traffic", dest_host="tracker.example"),
            flow("f4", "ff:ff", 5, "Block All Traffic", direction="in"),
            flow("f5", "aa:02", 9 * 24 * 60, "Block All Traffic"),   # older than the week
        ], NOW)


class OverviewTest(QueriesTest):
    def setUp(self):
        super().setUp()
        self.o = queries.overview(self.db, NOW, NOISE)

    def test_timeline_is_the_last_seven_days_of_closed_hours(self):
        timeline = self.o["timeline"]
        self.assertEqual(len(timeline), 7 * 24)
        self.assertEqual((timeline[0]["t"], timeline[-1]["t"]), (TOP - 7 * DAY, TOP - HOUR))

    def test_an_hour_sums_all_devices(self):
        self.assertEqual(self.o["timeline"][-1],
                         {"t": TOP - HOUR, "down": 1400, "up": 150, "known": True})

    def test_an_hour_read_with_no_traffic_is_known_and_zero(self):
        self.assertEqual(self.o["timeline"][-3],
                         {"t": TOP - 3 * HOUR, "down": 0, "up": 0, "known": True})

    def test_an_hour_never_read_is_not_known(self):
        self.assertFalse(self.o["timeline"][-4]["known"])

    def test_totals_for_the_last_day_and_week(self):
        self.assertEqual(self.o["totals"], {"day": {"down": 1700, "up": 150},
                                            "week": {"down": 1800, "up": 150}})

    def test_devices_are_counted(self):
        self.assertEqual(self.o["devices"], {"known": 3, "online": 2})

    def test_top_devices_of_the_day_are_named_and_ordered_by_traffic(self):
        self.assertEqual([(d["name"], d["down"], d["up"]) for d in self.o["top_devices"]],
                         [("Laptop", 900, 100), ("TV", 800, 50)])

    def test_top_apps_of_the_day_are_ordered_by_traffic(self):
        self.assertEqual([(a["app"], a["category"], a["down"]) for a in self.o["top_apps"]],
                         [("Teams", "VoIP", 900), ("Netflix", "Streaming", 800)])

    def test_blocked_flows_of_the_day_are_split_into_routine_and_other(self):
        self.assertEqual(self.o["blocked"], {"routine": 2, "other": 2})

    def test_coverage_counts_the_hours_that_have_data(self):
        self.assertEqual(self.o["coverage"], {"day": 3, "week": 4})

    def test_an_empty_database_has_no_hours_with_data(self):
        db = store.open_db(":memory:")
        self.addCleanup(db.close)
        self.assertEqual(queries.overview(db, NOW, NOISE)["coverage"], {"day": 0, "week": 0})


class DevicesTest(QueriesTest):
    def setUp(self):
        super().setUp()
        self.result = queries.devices(self.db, NOW)
        self.rows = self.result["devices"]

    def test_every_device_is_listed_busiest_of_the_week_first(self):
        self.assertEqual([d["name"] for d in self.rows], ["Laptop", "TV", "Old printer"])

    def test_a_device_carries_its_day_and_week_traffic(self):
        tv = self.rows[1]
        self.assertEqual((tv["day"], tv["week"], tv["online"], tv["kind"]),
                         ({"down": 800, "up": 50}, {"down": 900, "up": 50}, True, "Smart TV"))

    def test_a_device_without_traffic_has_zero_totals(self):
        printer = self.rows[2]
        self.assertEqual((printer["week"], printer["online"]), ({"down": 0, "up": 0}, False))

    def test_the_list_says_how_many_hours_have_data(self):
        self.assertEqual(self.result["coverage"], {"day": 3, "week": 4})


class DeviceTest(QueriesTest):
    def setUp(self):
        super().setUp()
        self.d = queries.device(self.db, "aa:01", NOW, NOISE)

    def test_an_unknown_device_is_none(self):
        self.assertIsNone(queries.device(self.db, "zz:zz", NOW, NOISE))

    def test_apps_of_the_week_are_summed_and_ordered(self):
        self.assertEqual(
            [(a["app"], a["down"], a["up"], a["seconds"]) for a in self.d["apps"]],
            [("Netflix", 800, 50, 60), ("YouTube", 100, 0, 0)])

    def test_timeline_holds_only_this_device(self):
        self.assertEqual(self.d["timeline"][-1],
                         {"t": TOP - HOUR, "down": 500, "up": 50, "known": True})

    def test_blocked_flows_of_this_device_are_split(self):
        self.assertEqual(self.d["blocked"]["routine"], 2)
        self.assertEqual(self.d["blocked"]["other"], [])

    def test_the_device_record_is_included(self):
        self.assertEqual((self.d["device"]["name"], self.d["device"]["mac"]), ("TV", "aa:01"))

    def test_the_device_page_says_how_many_hours_have_data(self):
        self.assertEqual(self.d["coverage"], {"day": 3, "week": 4})

    def test_the_device_page_says_how_many_blocked_flows_there_are_in_all(self):
        laptop = queries.device(self.db, "aa:02", NOW, NOISE)
        self.assertEqual((len(laptop["blocked"]["other"]), laptop["blocked"]["other_total"]),
                         (1, 1))


class BlockedTest(QueriesTest):
    def setUp(self):
        super().setUp()
        self.b = queries.blocked(self.db, NOW, NOISE)

    def test_policies_of_the_week_are_counted_and_routine_ones_marked(self):
        self.assertEqual(self.b["policies"], [
            {"policy": "Block All Traffic", "flows": 2, "routine": False},
            {"policy": "Block Invalid Traffic", "flows": 2, "routine": True}])

    def test_flows_that_are_not_routine_are_listed_newest_first(self):
        self.assertEqual([f["flow_id"] for f in self.b["other"]], ["f4", "f3"])

    def test_a_listed_flow_names_its_device_and_destination(self):
        f3 = self.b["other"][1]
        self.assertEqual(
            (f3["device"], f3["remote_host"], f3["remote_ip"], f3["remote_port"],
             f3["country"], f3["direction"], f3["policy"]),
            ("Laptop", "tracker.example", "203.0.113.5", 443, "DE", "out",
             "Block All Traffic"))

    def test_a_flow_from_a_device_that_is_not_listed_has_no_device_name(self):
        self.assertIsNone(self.b["other"][0]["device"])

    def test_a_cut_list_says_how_many_flows_there_are_in_all(self):
        store.upsert_flows(self.db, [flow("many-%d" % i, "aa:02", 60 + i, "Block All Traffic")
                                     for i in range(205)], NOW)
        b = queries.blocked(self.db, NOW, NOISE)
        self.assertEqual((len(b["other"]), b["other_total"]), (200, 207))


class StatusTest(QueriesTest):
    def test_status_reports_the_last_good_sync_of_each_source(self):
        store.set_last_good(self.db, "flows", 4242)
        self.assertEqual(queries.status(self.db)["last_good"], {"flows": 4242})


if __name__ == "__main__":
    unittest.main()
