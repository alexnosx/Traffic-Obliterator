"""UniFi adapter mapping, against responses shaped like the real router's
with names and addresses replaced."""
import unittest

from netdash.adapters.base import RouterError
from netdash.adapters.unifi import UniFiAdapter

ACTIVE = [{
    "display_name": "Kitchen speaker", "hostname": "speaker", "mac": "aa:aa:aa:00:00:01",
    "ip": "192.168.1.60", "oui": "Speaker Corp", "is_wired": False, "radio": "na",
    "signal": -60, "first_seen": 1000, "last_seen": 2000, "model_name": "Smart Speaker"}]
HISTORY = [{
    "display_name": "Old printer", "mac": "aa:aa:aa:00:00:02", "last_ip": "192.168.1.29",
    "oui": "Printer Corp", "is_wired": True, "first_seen": 500, "last_seen": 900,
    "model_name": "Printer"}]
USAGE = {"client_usage_by_app": [{
    "client": {"mac": "aa:aa:aa:00:00:01"},
    "usage_by_app": [
        {"application": 5, "category": 4, "bytes_received": 900, "bytes_transmitted": 100,
         "activity_seconds": 30},
        {"application": 77, "category": 9, "bytes_received": 1, "bytes_transmitted": 2,
         "activity_seconds": 3}]}]}
APPS = {"data": [{"id": (4 << 16) + 5, "name": "Netflix"}]}
CATEGORIES = {"data": [{"id": 4, "name": "Streaming"}]}
OUTGOING = {
    "id": "flow-out", "time": 111, "direction": "outgoing", "action": "blocked", "count": 3,
    "protocol": "TCP", "service": "HTTPS",
    "policies": [{"name": "Block Invalid Traffic"}],
    "source": {"mac": "aa:aa:aa:00:00:01", "ip": "192.168.1.60", "port": 50000},
    "destination": {"ip": "203.0.113.9", "port": 443, "region": "DE", "domains": []},
    "traffic_data": {"bytes_rx": 40}}
INCOMING = {
    "id": "flow-in", "time": 222, "direction": "incoming", "action": "blocked", "count": 1,
    "protocol": "UDP", "service": "OTHER", "policies": [],
    "source": {"ip": "198.51.100.7", "port": 53, "region": "US"},
    "destination": {"mac": "aa:aa:aa:00:00:99", "ip": "100.64.0.1", "port": 40000,
                    "domains": []},
    "traffic_data": {"bytes_rx": 60}}


def adapter_with(responses):
    """An adapter whose HTTP layer answers from a table of path fragments."""
    adapter = UniFiAdapter({"host": "https://router.test", "api_key": "test-key"})
    adapter.calls = []

    def fake_request(method, path, body=None, timeout=20):
        adapter.calls.append((method, path, body))
        for fragment, answer in responses.items():
            if fragment in path:
                payload = answer(body) if callable(answer) else answer
                return 200, payload, ""
        return 404, None, "not found"

    adapter._request = fake_request
    return adapter


class DevicesTest(unittest.TestCase):
    def setUp(self):
        adapter = adapter_with({"clients/active": ACTIVE, "clients/history": HISTORY})
        self.devices = {d.mac: d for d in adapter.get_devices()}

    def test_active_and_remembered_devices_are_both_listed(self):
        self.assertEqual(sorted(self.devices), ["aa:aa:aa:00:00:01", "aa:aa:aa:00:00:02"])

    def test_active_device_is_online_with_its_details(self):
        d = self.devices["aa:aa:aa:00:00:01"]
        self.assertEqual(
            (d.name, d.ip, d.vendor, d.kind, d.link, d.band, d.signal_dbm, d.online),
            ("Kitchen speaker", "192.168.1.60", "Speaker Corp", "Smart Speaker",
             "wifi", "5", -60, True))

    def test_remembered_device_is_offline_and_keeps_its_last_address(self):
        d = self.devices["aa:aa:aa:00:00:02"]
        self.assertEqual((d.online, d.ip, d.link), (False, "192.168.1.29", "wired"))

    def test_router_seconds_become_milliseconds(self):
        d = self.devices["aa:aa:aa:00:00:01"]
        self.assertEqual((d.first_seen_ms, d.last_seen_ms), (1000000, 2000000))


class AppUsageTest(unittest.TestCase):
    def setUp(self):
        self.adapter = adapter_with({
            "/traffic?": USAGE, "dpi/applications": lambda body: APPS if not
            self.adapter.calls[-1][1].endswith("offset=1") else {"data": []},
            "dpi/categories": CATEGORIES})
        self.rows = self.adapter.get_app_usage(3600000, 7200000)

    def test_known_app_gets_its_name_and_category(self):
        row = self.rows[0]
        self.assertEqual((row.app, row.category), ("Netflix", "Streaming"))

    def test_received_is_download_and_transmitted_is_upload(self):
        row = self.rows[0]
        self.assertEqual((row.bytes_down, row.bytes_up, row.activity_seconds), (900, 100, 30))

    def test_row_carries_the_device_and_the_queried_window(self):
        row = self.rows[0]
        self.assertEqual((row.device_mac, row.start_ms, row.end_ms),
                         ("aa:aa:aa:00:00:01", 3600000, 7200000))

    def test_app_missing_from_the_catalog_keeps_its_own_key(self):
        known, unknown = self.rows
        self.assertNotEqual(known.app_key, unknown.app_key)
        self.assertEqual(unknown.app, "Unknown app %d" % ((9 << 16) + 77))

    def test_window_is_sent_to_the_router(self):
        path = [p for _, p, _ in self.adapter.calls if "/traffic?" in p][0]
        self.assertIn("start=3600000&end=7200000", path)

    def test_catalog_is_read_once_for_many_windows(self):
        self.adapter.get_app_usage(7200000, 10800000)
        categories = [p for _, p, _ in self.adapter.calls if "dpi/categories" in p]
        self.assertEqual(len(categories), 1)


class FlowsTest(unittest.TestCase):
    def test_outgoing_flow_has_the_device_as_source(self):
        adapter = adapter_with({"traffic-flows": {"data": [OUTGOING], "has_next": False}})
        f = list(adapter.get_flows(0, 999))[0]
        self.assertEqual(
            (f.flow_id, f.ts_ms, f.device_mac, f.dest_ip, f.dest_port, f.country,
             f.direction, f.protocol, f.service, f.action, f.policy, f.count, f.bytes_up),
            ("flow-out", 111, "aa:aa:aa:00:00:01", "203.0.113.9", 443, "DE",
             "out", "tcp", "https", "blocked", "Block Invalid Traffic", 3, 40))

    def test_incoming_flow_has_the_device_as_destination(self):
        adapter = adapter_with({"traffic-flows": {"data": [INCOMING], "has_next": False}})
        f = list(adapter.get_flows(0, 999))[0]
        self.assertEqual(
            (f.device_mac, f.dest_ip, f.dest_port, f.country, f.direction, f.bytes_down,
             f.policy),
            ("aa:aa:aa:00:00:99", "198.51.100.7", 53, "US", "in", 60, ""))

    def test_every_page_is_read_within_the_same_time_range(self):
        pages = [{"data": [OUTGOING], "has_next": True},
                 {"data": [INCOMING], "has_next": False}]
        adapter = adapter_with({"traffic-flows": lambda body: pages[body["pageNumber"]]})
        flows = list(adapter.get_flows(100, 900))
        self.assertEqual([f.flow_id for f in flows], ["flow-out", "flow-in"])
        self.assertEqual([body for _, _, body in adapter.calls], [
            {"timestampFrom": 100, "timestampTo": 900, "pageNumber": 0, "pageSize": 200},
            {"timestampFrom": 100, "timestampTo": 900, "pageNumber": 1, "pageSize": 200}])


class FailureTest(unittest.TestCase):
    def test_a_failed_query_raises_instead_of_looking_empty(self):
        adapter = adapter_with({})
        with self.assertRaises(RouterError):
            adapter.get_devices()
        with self.assertRaises(RouterError):
            list(adapter.get_flows(0, 999))
        with self.assertRaises(RouterError):
            adapter.get_app_usage(0, 3600000)

    def test_probe_finishes_when_the_app_catalog_breaks_midway(self):
        adapter = UniFiAdapter({"host": "https://router.test", "api_key": "test-key"})

        def fake_request(method, path, body=None, timeout=20):
            if "dpi/applications" in path:
                first_page = path.endswith("limit=200") or path.endswith("offset=0")
                return (200, APPS, "") if first_page else (500, None, "boom")
            if "/traffic?" in path:
                return 200, {"total_usage_by_app": [{"application": 5, "category": 4}]}, ""
            return 200, {}, ""

        adapter._request = fake_request
        result = adapter.probe()
        self.assertTrue(result["reachable"])
        self.assertNotIn("App names", result["findings"])

    def test_an_empty_app_catalog_raises_instead_of_naming_nothing(self):
        adapter = adapter_with({"/traffic?": USAGE, "dpi/applications": {"data": []},
                                "dpi/categories": CATEGORIES})
        with self.assertRaises(RouterError):
            adapter.get_app_usage(0, 3600000)


if __name__ == "__main__":
    unittest.main()
