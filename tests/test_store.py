import unittest

from netdash import store
from netdash.adapters.base import AppUsage, Device, Flow

HOUR = 3600 * 1000


def flow(flow_id="f1", **changes):
    values = dict(flow_id=flow_id, ts_ms=1000, device_mac="aa:aa", dest_ip="203.0.113.5",
                  dest_port=443, protocol="tcp", action="blocked",
                  policy="Block Invalid Traffic", count=1)
    values.update(changes)
    return Flow(**values)


def usage(start=0, end=HOUR, **changes):
    values = dict(device_mac="aa:aa", app_key="app-1", app="Netflix", category="Streaming",
                  bytes_up=10, bytes_down=100, activity_seconds=60,
                  start_ms=start, end_ms=end)
    values.update(changes)
    return AppUsage(**values)


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.db = store.open_db(":memory:")
        self.addCleanup(self.db.close)

    def rows(self, sql):
        return [tuple(row) for row in self.db.execute(sql)]

    def test_same_flow_stored_twice_is_one_row(self):
        store.upsert_flows(self.db, [flow()], now_ms=5000)
        store.upsert_flows(self.db, [flow()], now_ms=6000)
        self.assertEqual(store.counts(self.db)["flows"], 1)

    def test_rereading_a_flow_replaces_its_values(self):
        store.upsert_flows(self.db, [flow(count=1)], now_ms=5000)
        store.upsert_flows(self.db, [flow(count=3)], now_ms=6000)
        self.assertEqual(self.rows("SELECT count FROM flows"), [(3,)])

    def test_rereading_a_flow_keeps_when_it_was_first_stored(self):
        store.upsert_flows(self.db, [flow()], now_ms=5000)
        store.upsert_flows(self.db, [flow(count=3)], now_ms=6000)
        self.assertEqual(self.rows("SELECT stored_ms FROM flows"), [(5000,)])

    def test_rereading_a_usage_window_replaces_its_bytes(self):
        store.upsert_app_usage(self.db, [usage(bytes_down=100)], now_ms=5000)
        store.upsert_app_usage(self.db, [usage(bytes_down=250)], now_ms=6000)
        self.assertEqual(self.rows("SELECT bytes_down, stored_ms FROM app_usage"),
                         [(250, 5000)])

    def test_hour_and_day_windows_with_the_same_start_are_two_rows(self):
        store.upsert_app_usage(self.db, [usage(0, HOUR), usage(0, 24 * HOUR)], now_ms=5000)
        self.assertEqual(store.counts(self.db)["app_usage"], 2)

    def test_app_names_are_stored_from_usage(self):
        store.upsert_app_usage(self.db, [usage()], now_ms=5000)
        self.assertEqual(self.rows("SELECT app_key, name, category FROM apps"),
                         [("app-1", "Netflix", "Streaming")])

    def test_device_seen_again_updates_name_and_keeps_first_stored(self):
        store.upsert_devices(self.db, [Device(mac="aa:aa", name="TV")], now_ms=5000)
        store.upsert_devices(self.db, [Device(mac="aa:aa", name="Living room TV")],
                             now_ms=6000)
        self.assertEqual(self.rows("SELECT mac, name, stored_ms FROM devices"),
                         [("aa:aa", "Living room TV", 5000)])

    def test_last_good_sync_is_none_before_any_sync(self):
        self.assertIsNone(store.last_good(self.db, "flows"))

    def test_last_good_sync_is_remembered_per_source(self):
        store.set_last_good(self.db, "flows", 7000)
        store.set_last_good(self.db, "flows", 9000)
        self.assertEqual(store.last_good(self.db, "flows"), 9000)
        self.assertIsNone(store.last_good(self.db, "devices"))


if __name__ == "__main__":
    unittest.main()
