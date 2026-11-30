import io
import json
import unittest
from unittest.mock import Mock

from netdash.openwrt_probe import qualify


SESSION = "f" * 32


def reply(result, status=200):
    response = io.BytesIO(json.dumps({"jsonrpc": "2.0", "id": 1,
                                    "result": result}).encode())
    response.status = status
    return response


class OpenWrtProbeTest(unittest.TestCase):
    def test_probe_checks_inventory_and_wan_without_returning_client_details(self):
        connection = Mock()
        connection.getresponse.side_effect = [
            reply([0, {"ubus_rpc_session": SESSION}]),
            reply([0, {"model": "ASUS TUF-AX6000", "release": {
                "version": "23.05.5", "revision": "r24106-10cc5fcd00"}}]),
            reply([0, {"dhcp_leases": [{"hostname": "private-device"}], "dhcp6_leases": []}]),
            reply([0, {"l3_device": "pppoe-wan"}]),
            reply([0, {"statistics": {"rx_bytes": 100, "tx_bytes": 20}}]),
        ]
        report = qualify(connection, "test-user", "test-password")
        requests = [json.loads(call.args[2])["params"] for call in connection.request.call_args_list]
        self.assertEqual([(p[1], p[2]) for p in requests], [
            ("session", "login"), ("system", "board"), ("luci-rpc", "getDHCPLeases"),
            ("network.interface.wan", "status"), ("network.device", "status"),
        ])
        self.assertEqual(requests[-1][3], {"name": "pppoe-wan"})
        self.assertEqual(report["dhcp_leases"], {"ipv4": 1, "ipv6": 0})
        self.assertEqual(report["wan"], {"interface": "pppoe-wan", "rx_bytes": 100, "tx_bytes": 20})
        for private in (SESSION, "private-device", "test-password"):
            self.assertNotIn(private, json.dumps(report))

    def test_denied_inventory_does_not_look_like_empty_leases(self):
        connection = Mock()
        connection.getresponse.side_effect = [
            reply([0, {"ubus_rpc_session": SESSION}]),
            reply([0, {"model": "ASUS TUF-AX6000", "release": {}}]),
            reply([6]),
            reply([0, {}]),
        ]
        report = qualify(connection, "test-user", "test-password")
        self.assertNotIn("dhcp_leases", report)
        self.assertIn("ubus status 6", report["errors"]["dhcp_leases"])

    def test_failed_http_authentication_stops_before_any_reads(self):
        connection = Mock()
        connection.getresponse.return_value = reply(["private-response"], status=403)
        report = qualify(connection, "test-user", "test-password")
        self.assertEqual(connection.request.call_count, 1)
        self.assertEqual(report, {"errors": {"login": "HTTP 403"}})
