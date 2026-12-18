import http.client
import json
import threading
import unittest
from contextlib import closing
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

from netdash import collector, store
from netdash.adapters import load_adapter
from netdash.web.server import App, make_server
from tests.test_openwrt_probe import SESSION, raw_reply, reply

LOGIN = [0, {"ubus_rpc_session": SESSION}]
NO_LEASES = [0, {"dhcp_leases": [], "dhcp6_leases": []}]
PERIODS = {"periods": ["2026-12-01", "2026-11-01"]}
COLUMNS = ["family", "mac", "ip", "layer7", "conns", "rx_bytes", "rx_pkts", "tx_bytes", "tx_pkts"]
NO_TRAFFIC = {"columns": COLUMNS, "data": []}
TRAFFIC = {"columns": COLUMNS, "data": [
    [4, "02:00:00:00:00:01", "192.0.2.3", "HTTPS", 3, 5000, 9, 700, 8],
    [6, "02:00:00:00:00:01", "2001:db8::3", "HTTPS", 1, 1000, 2, 300, 2],
    [4, "02:00:00:00:00:01", "192.0.2.3", None, 1, 10, 1, 20, 1],
    [4, "02:00:00:00:00:02", "192.0.2.4", "DNS", 1, 50, 1, 60, 1],
    [4, "00:00:00:00:00:00", "192.0.2.8", "DNS", 1, 5, 1, 6, 1],
    [4, "00:00:00:00:00:00", "192.0.2.9", "DNS", 1, 1, 1, 2, 1]]}


class OpenWrtAdapterTest(unittest.TestCase):
    def setUp(self):
        self.db = store.open_db(":memory:")
        self.addCleanup(self.db.close)
        with patch("getpass.getpass", return_value="fixture-password"):
            adapter = load_adapter({"adapter": "openwrt", "host": "https://router.test",
                                    "username": "monitor"})
        self.app = App(self.db, adapter)
        transport = patch("http.client.HTTPSConnection")
        self.connection = transport.start().return_value
        self.addCleanup(transport.stop)

    def sync(self, lease_response, now, traffic=NO_TRAFFIC, traffic_status=200):
        self.connection.getresponse = Mock(side_effect=[
            reply(LOGIN), reply(lease_response),
            reply(LOGIN), raw_reply(PERIODS), raw_reply(traffic, traffic_status),
        ])
        return collector.sync(self.app.adapter, self.db, now)

    def test_registered_adapter_loads_and_a_failed_read_keeps_last_snapshot(self):
        response = [0, {"dhcp_leases": [
            {"hostname": "Fixture PC", "ipaddr": "192.0.2.3", "macaddr": "02:00:00:00:00:01"},
        ], "dhcp6_leases": [{"ip6addr": "2001:db8::2"}]}]
        self.assertEqual(set(self.sync(response, 1000)), {"dhcp_leases", "device_traffic"})
        snapshot = self.app.get("/api/dhcp-leases", {})
        self.assertEqual(snapshot["last_good_ms"], 1000)
        self.assertEqual([item["ip"] for item in snapshot["leases"]], ["192.0.2.3", "2001:db8::2"])
        self.assertFalse(self.sync([0, {"dhcp_leases": []}], 2000)["dhcp_leases"]["ok"])
        self.assertEqual(self.app.get("/api/dhcp-leases", {}), snapshot)
        self.assertTrue(self.sync([0, {"dhcp_leases": [], "dhcp6_leases": []}], 3000)["dhcp_leases"]["ok"])
        self.assertEqual(self.app.get("/api/dhcp-leases", {}), {"last_good_ms": 3000, "leases": []})

    def test_a_delegated_ipv6_prefix_does_not_stop_the_lease_read(self):
        response = [0, {"dhcp_leases": [{"ipaddr": "192.0.2.3"}], "dhcp6_leases": [
            {"ip6addr": "2001:db8:0:4::/62"}, {"ip6addr": "2001:db8::2/128"}]}]
        self.assertTrue(self.sync(response, 1000)["dhcp_leases"]["ok"])
        self.assertEqual([item["ip"] for item in self.app.get("/api/dhcp-leases", {})["leases"]],
                         ["192.0.2.3", "2001:db8:0:4::/62", "2001:db8::2"])
        for bad in ("2001:db8::/129", "not-an-address", "192.0.2.3"):
            response = [0, {"dhcp_leases": [], "dhcp6_leases": [{"ip6addr": bad}]}]
            self.assertFalse(self.sync(response, 2000)["dhcp_leases"]["ok"])

    def test_config_fingerprint_reaches_the_connection_settings(self):
        config = {"adapter": "openwrt", "host": "https://192.0.2.1", "username": "monitor"}
        with patch("getpass.getpass", return_value="fixture-password"):
            adapter = load_adapter(dict(config, cert_sha256="AB" * 32))
            self.assertEqual(adapter.settings["context"].fingerprint, "ab" * 32)
            with self.assertRaisesRegex(SystemExit, "cert_sha256"):
                load_adapter(dict(config, cert_sha256="abc"))

    def test_access_denied_does_not_create_a_snapshot(self):
        self.assertFalse(self.sync([6], 1000)["dhcp_leases"]["ok"])
        self.assertEqual(self.app.get("/api/dhcp-leases", {}), {"last_good_ms": None, "leases": []})

    def test_shared_probe_omits_credentials_tokens_and_client_data(self):
        self.connection.getresponse.side_effect = [
            reply([0, {"ubus_rpc_session": SESSION}]),
            reply([0, {"model": "ASUS TUF-AX6000", "release": {"version": "23.05.5"}}]),
            reply([0, {"dhcp_leases": [{"hostname": "private-device", "ipaddr": "192.0.2.3"}],
                       "dhcp6_leases": []}]),
            reply([0, {"l3_device": "wan"}]),
            reply([0, {"statistics": {"rx_bytes": 100, "tx_bytes": 20}}]),
            reply(LOGIN), raw_reply(PERIODS), raw_reply(TRAFFIC),
        ]
        report = self.app.adapter.probe()
        self.assertEqual(report["verdict"], {"dhcp_leases": True, "device_traffic": True})
        for private in ("private-device", "192.0.2.3", "02:00:00:00:00:01", "fixture-password", SESSION):
            self.assertNotIn(private, json.dumps(report))

    def test_traffic_is_added_up_per_device_and_split_by_type(self):
        leases = [0, {"dhcp_leases": [{"hostname": "Fixture PC", "ipaddr": "192.0.2.3",
                                       "macaddr": "02:00:00:00:00:01"}], "dhcp6_leases": []}]
        self.assertTrue(self.sync(leases, 1000, TRAFFIC)["device_traffic"]["ok"])
        view = self.app.get("/api/device-traffic", {})
        self.assertEqual((view["last_good_ms"], view["period_start"]), (1000, "2026-12-01"))
        self.assertEqual(view["devices"][0], {
            "mac": "02:00:00:00:00:01", "name": "Fixture PC", "ips": ["192.0.2.3", "2001:db8::3"],
            "down": 6010, "up": 1020, "types": [
                {"type": "HTTPS", "down": 6000, "up": 1000}, {"type": "Other", "down": 10, "up": 20}]})
        # Traffic the router could not tie to a device stays apart, by address.
        self.assertEqual([(d["mac"], d["name"], d["ips"]) for d in view["devices"][1:]], [
            ("02:00:00:00:00:02", "", ["192.0.2.4"]), ("", "", ["192.0.2.8"]), ("", "", ["192.0.2.9"])])

    def test_traffic_is_read_with_the_request_the_routers_own_page_makes(self):
        self.sync(NO_LEASES, 1000)
        sent = [call.args for call in self.connection.request.call_args_list
                if call.args[1] != "/ubus"]
        self.assertEqual([args[:2] for args in sent], [("POST", "/cgi-bin/cgi-exec")] * 2)
        self.assertEqual([parse_qs(args[2]) for args in sent], [
            {"sessionid": [SESSION], "command": ["/usr/libexec/nlbwmon-action periods"]},
            {"sessionid": [SESSION],
             "command": ["/usr/libexec/nlbwmon-action download -g family,mac,ip,layer7"]}])

    def test_a_failed_traffic_read_keeps_the_last_totals(self):
        self.sync(NO_LEASES, 1000, TRAFFIC)
        good = self.app.get("/api/device-traffic", {})
        bad_row = dict(TRAFFIC, data=[[4, "02:00:00:00:00:01", "192.0.2.3", "DNS", 1, -5, 1, 6, 1]])
        for traffic, status in ((TRAFFIC, 403), ({"columns": ["mac"], "data": []}, 200),
                                (bad_row, 200), ([], 200)):
            report = self.sync(NO_LEASES, 2000, traffic, status)
            self.assertFalse(report["device_traffic"]["ok"])
            self.assertTrue(report["dhcp_leases"]["ok"])
            self.assertEqual(self.app.get("/api/device-traffic", {}), good)

    def test_a_new_read_replaces_the_totals_instead_of_adding_to_them(self):
        self.sync(NO_LEASES, 1000, TRAFFIC)
        self.sync(NO_LEASES, 2000, TRAFFIC)
        self.assertEqual(self.app.get("/api/device-traffic", {})["devices"][0]["down"], 6010)
        self.sync(NO_LEASES, 3000)
        self.assertEqual(self.app.get("/api/device-traffic", {}),
                         {"last_good_ms": 3000, "period_start": "", "devices": []})

    def test_dashboard_uses_the_lease_view_and_hides_unsupported_api_routes(self):
        self.sync([0, {"dhcp_leases": [{"ipaddr": "192.0.2.3"}], "dhcp6_leases": []}], 1000)
        server = make_server(self.app, 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with closing(http.client.HTTPConnection("127.0.0.1", server.server_address[1],
                                                    timeout=5)) as connection:
                connection.request("GET", "/")
                self.assertIn(b'data-inventory="dhcp-leases"', connection.getresponse().read())
                connection.request("GET", "/api/dhcp-leases")
                self.assertEqual(json.load(connection.getresponse())["leases"][0]["ip"], "192.0.2.3")
                connection.request("GET", "/api/blocked")
                response = connection.getresponse()
                self.assertEqual(response.status, 404)
                response.read()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
