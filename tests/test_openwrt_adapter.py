import http.client
import json
import threading
import unittest
from contextlib import closing
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

from netdash import collector, store
from netdash.adapters import load_adapter
from netdash.adapters.base import RouterError
from netdash.web.server import App, make_server, read_names
from tests.test_openwrt_probe import SESSION, raw_reply, reply
from tests.test_saved_login import CONFIG, LOGIN, isolate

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
NO_CONNECTIONS = [0, {"result": []}]


def opened(src, dst, dport="443", size="100", layer4="TCP"):
    return {"layer3": "IPV4", "layer4": layer4, "src": src, "dst": dst, "sport": "50000",
            "dport": dport, "bytes": size, "packets": "1"}


class OpenWrtAdapterTest(unittest.TestCase):
    def setUp(self):
        self.db = store.open_db(":memory:")
        self.addCleanup(self.db.close)
        isolate(self)
        self.connection.getresponse.return_value = reply(LOGIN)
        with patch("getpass.getpass", return_value="fixture-password"):
            adapter = load_adapter(CONFIG)
        self.app = App(self.db, adapter)
        self.connection.reset_mock()

    def sync(self, lease_response, now, traffic=NO_TRAFFIC, traffic_status=200,
             connections=NO_CONNECTIONS):
        self.connection.getresponse = Mock(side_effect=[
            reply(LOGIN), reply(lease_response),
            reply(LOGIN), raw_reply(PERIODS), raw_reply(traffic, traffic_status),
            reply(LOGIN), reply(connections),
        ])
        return collector.sync(self.app.adapter, self.db, now)

    def test_registered_adapter_loads_and_a_failed_read_keeps_last_snapshot(self):
        response = [0, {"dhcp_leases": [
            {"hostname": "Fixture PC", "ipaddr": "192.0.2.3", "macaddr": "02:00:00:00:00:01"},
        ], "dhcp6_leases": [{"ip6addr": "2001:db8::2"}]}]
        self.assertEqual(set(self.sync(response, 1000)), {"dhcp_leases", "device_traffic", "connections"})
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
        config = dict(CONFIG, host="https://192.0.2.1")
        self.connection.getresponse.return_value = reply(LOGIN)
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

    def connect(self, *rows, now=1000):
        leases = [0, {"dhcp_leases": [{"hostname": "Fixture PC", "ipaddr": "192.0.2.3",
                                       "macaddr": "02:00:00:00:00:01"}], "dhcp6_leases": []}]
        report = self.sync(leases, now, TRAFFIC, connections=[0, {"result": list(rows)}])
        self.assertTrue(report["connections"]["ok"], report["connections"])
        return [(d["device"], c["remote_ip"], c["protocol"], c["port"], c["bytes"])
                for d in self.app.get("/api/connections", {})["devices"] for c in d["connections"]]

    def test_connections_are_added_up_per_device_address_and_port(self):
        self.assertEqual(self.connect(
            opened("192.0.2.3", "203.0.113.7", size="100"),
            opened("192.0.2.3", "203.0.113.7", size=50),
            opened("192.0.2.3", "203.0.113.7", dport="993", size="0"),
            # The same device over IPv6, in the long form the router uses.
            opened("2001:0db8:0000:0000:0000:0000:0000:0003", "2001:db8:ffff::9", "443", "900", "UDP"),
            opened("192.0.2.4", "203.0.113.7", size="20"),
            opened("192.0.2.8", "203.0.113.8", size="10"),
        ), [("Fixture PC", "2001:db8:ffff::9", "UDP", 443, 900),
            ("Fixture PC", "203.0.113.7", "TCP", 443, 150),
            ("Fixture PC", "203.0.113.7", "TCP", 993, None),
            ("02:00:00:00:00:02", "203.0.113.7", "TCP", 443, 20),
            ("192.0.2.8", "203.0.113.8", "TCP", 443, 10)])
        self.assertEqual([d["bytes"] for d in self.app.get("/api/connections", {})["devices"]], [1050, 20, 10])

    def test_a_device_the_router_has_not_listed_yet_is_shown_by_its_address(self):
        self.assertEqual([row[0] for row in self.connect(
            opened("192.168.7.9", "203.0.113.7", size="2"),
            opened("2001:db8::abcd", "2001:db8:ffff::9", size="1"))], ["192.168.7.9", "2001:db8::abcd"])

    def test_only_connections_from_a_device_to_the_internet_are_shown(self):
        self.assertEqual(self.connect(
            opened("192.0.2.3", "192.0.2.4"), opened("192.0.2.3", "192.168.1.1", "53"),
            opened("192.0.2.3", "224.0.0.251"), opened("2001:db8::3", "fd00:1::1"), opened("192.0.2.3", "255.255.255.255"),
            opened("2001:db8::3", "2001:db8::1", "53"), opened("fe80::1", "ff02::fb"),
            opened("198.51.100.1", "203.0.113.7"),    # the router itself
            opened("203.0.113.7", "198.51.100.1")), [])  # from the internet

    def test_a_lease_without_a_host_name_does_not_hide_the_name(self):
        leases = [0, {"dhcp_leases": [{"hostname": "Fixture PC", "ipaddr": "192.0.2.3",
                                       "macaddr": "02:00:00:00:00:01"}],
                      "dhcp6_leases": [{"ip6addr": "2001:db8::3", "macaddr": "02:00:00:00:00:01"}]}]
        self.sync(leases, 1000, connections=[0, {"result": [opened("192.0.2.3", "203.0.113.7")]}])
        self.assertEqual(self.app.get("/api/connections", {})["devices"][0]["device"], "Fixture PC")

    def test_a_lease_without_a_mac_address_does_not_split_a_device(self):
        leases = [0, {"dhcp_leases": [], "dhcp6_leases": [{"ip6addr": "2001:db8::3"},
                                                          {"ip6addr": "2001:db8:0:5::7"}]}]
        self.sync(leases, 1000, TRAFFIC, connections=[0, {"result": [
            opened("192.0.2.3", "203.0.113.7", size="5"), opened("2001:db8::3", "2001:db8:ffff::9", size="4"),
            opened("2001:db8:0:5::7", "2001:db8:ffff::9", size="3")]}])
        self.assertEqual([(d["device"], d["bytes"]) for d in self.app.get("/api/connections", {})["devices"]],
                         [("02:00:00:00:00:01", 9), ("2001:db8:0:5::7", 3)])

    def test_a_connection_without_a_port_or_byte_count_is_kept(self):
        row = {"layer4": "ICMP", "src": "192.0.2.3", "dst": "203.0.113.7"}
        self.assertEqual(self.connect(row), [("Fixture PC", "203.0.113.7", "ICMP", None, None)])
        self.assertIsNone(self.app.get("/api/connections", {})["devices"][0]["bytes"])

    def test_an_address_two_devices_have_used_is_not_given_to_either(self):
        traffic = dict(TRAFFIC, data=TRAFFIC["data"] + [
            [4, "02:00:00:00:00:05", "192.0.2.4", "DNS", 1, 50, 1, 60, 1]])
        self.sync(NO_LEASES, 1000, traffic, connections=[0, {"result": [opened("192.0.2.4", "203.0.113.7")]}])
        self.assertEqual(self.app.get("/api/connections", {})["devices"][0]["device"], "192.0.2.4")

    def test_names_from_config_are_used_everywhere(self):
        mac, ip = "02:00:00:00:00:01", "192.0.2.3"
        for names in ({mac.upper(): "Desktop"}, {ip: "Desktop"}, {mac: "Desktop", ip: "Other"}):
            self.app.names = read_names({"names": names})
            self.assertEqual(self.connect(opened(ip, "203.0.113.7"))[0][0], "Desktop")
            self.assertEqual(self.app.get("/api/device-traffic", {})["devices"][0]["name"], "Desktop")
            self.assertEqual(self.app.get("/api/dhcp-leases", {})["leases"][0]["hostname"], "Desktop")
        self.app.names = read_names({"names": {"192.0.2.8": "Printer"}})  # no MAC address known
        rows = self.app.get("/api/device-traffic", {})["devices"]
        self.assertEqual([d["name"] for d in rows if d["ips"] == ["192.0.2.8"]], ["Printer"])
        self.assertEqual(read_names({}), {})
        for bad in ([], {"a": 5}, {"a": " "}):
            with self.assertRaisesRegex(SystemExit, "names"):
                read_names({"names": bad})

    def test_a_name_by_ip_address_works_without_a_lease_for_it(self):
        mac, ip = "02:00:00:00:00:01", "192.0.2.3"
        self.app.names = read_names({"names": {ip: "Printer"}})
        self.app.recorder = Mock(**{"state.return_value": {"on": False, "last_packet_ms": None, "error": None}})
        with self.db:
            store.add_destinations(self.db, {(0, mac, "203.0.113.7", "TCP", 443): [1, 1]}, {})
        lease = [0, {"dhcp_leases": [], "dhcp6_leases": [{"ip6addr": "2001:db8::3"}]}]
        self.sync(lease, 1000, TRAFFIC, connections=[0, {"result": [opened(ip, "203.0.113.7")]}])
        self.assertEqual(self.app.get("/api/device-traffic", {})["devices"][0]["name"], "Printer")
        self.assertEqual(self.app.get("/api/connections", {})["devices"][0]["device"], "Printer")
        self.assertEqual(self.app.get("/api/destinations", {})["devices"][0]["device"], "Printer")
        self.assertEqual(self.app.get("/api/dhcp-leases", {})["leases"][0]["hostname"], "Printer")

    def test_a_name_by_ip_address_is_not_given_to_devices_that_shared_it(self):
        traffic = dict(TRAFFIC, data=[[4, "02:00:00:00:00:0%d" % n, "192.0.2.4", "DNS", 1, 5, 1, 6, 1]
                                      for n in (5, 6)])
        self.app.names = read_names({"names": {"192.0.2.4": "Printer"}})
        self.sync(NO_LEASES, 1000, traffic, connections=[0, {"result": [opened("192.0.2.4", "203.0.113.7")]}])
        self.assertEqual([d["name"] for d in self.app.get("/api/device-traffic", {})["devices"]], ["", ""])
        self.assertEqual(self.app.get("/api/connections", {})["devices"][0]["device"], "Printer")

    def test_a_new_read_replaces_the_connections_and_a_failed_one_keeps_them(self):
        self.connect(opened("192.0.2.3", "203.0.113.7"))
        self.assertEqual(len(self.connect(opened("192.0.2.3", "203.0.113.8"), now=2000)), 1)
        good = self.app.get("/api/connections", {})
        self.assertEqual((good["last_good_ms"], good["devices"][0]["connections"][0]["remote_ip"]), (2000, "203.0.113.8"))
        for bad in ([6], [0, {}], [0, {"result": [5]}], [0, {"result": [{"layer4": "TCP"}]}],
                    [0, {"result": [opened("192.0.2.3", "nowhere")]}],
                    [0, {"result": [opened("192.0.2.3", "203.0.113.7", size="-5")]}],
                    [0, {"result": [opened("192.0.2.3", "203.0.113.7", dport="http")]}]):
            report = self.sync(NO_LEASES, 3000, connections=bad)
            self.assertFalse(report["connections"]["ok"], bad)
            self.assertTrue(report["device_traffic"]["ok"])
        self.assertEqual(self.app.get("/api/connections", {})["last_good_ms"], 2000)

    def test_connections_are_read_with_the_request_the_routers_own_page_makes(self):
        self.sync(NO_LEASES, 1000)
        self.assertEqual(json.loads(self.connection.request.call_args.args[2])["params"],
                         [SESSION, "luci", "getConntrackList", {}])

    def test_the_exporter_is_started_and_stopped_by_name_and_nothing_else(self):
        for on, action in ((True, "start"), (False, "stop")):
            self.connection.getresponse = Mock(side_effect=[reply(LOGIN), reply([0, {"result": True}])])
            self.app.adapter.set_exporter(on)
            self.assertEqual(json.loads(self.connection.request.call_args.args[2])["params"],
                             [SESSION, "luci", "setInitAction", {"name": "softflowd", "action": action}])
        for answer in ([0, {"result": False}], [0, {"error": "No such init script"}], [6]):
            self.connection.getresponse = Mock(side_effect=[reply(LOGIN), reply(answer)])
            with self.assertRaises(RouterError):
                self.app.adapter.set_exporter(True)

    def test_a_running_exporter_is_found_in_the_process_list(self):
        for commands, expected in ((["/usr/sbin/softflowd -d -i br-lan", "[kworker]"], True),
                                   (["/sbin/procd", "grep softflowd", ""], False), ([], False)):
            self.connection.getresponse = Mock(side_effect=[
                reply(LOGIN), reply([0, {"result": [{"PID": "1", "COMMAND": c} for c in commands]}])])
            self.assertEqual(self.app.adapter.exporter_running(), expected)
        self.connection.getresponse = Mock(side_effect=[reply(LOGIN), reply([0, {}])])
        with self.assertRaises(RouterError):
            self.app.adapter.exporter_running()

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
