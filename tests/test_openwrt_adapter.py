import http.client
import json
import threading
import unittest
from contextlib import closing
from unittest.mock import Mock, patch

from netdash import collector, store
from netdash.adapters import load_adapter
from netdash.web.server import App, make_server
from tests.test_openwrt_probe import SESSION, reply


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

    def sync(self, lease_response, now):
        self.connection.getresponse = Mock(side_effect=[
            reply([0, {"ubus_rpc_session": SESSION}]), reply(lease_response),
        ])
        return collector.sync(self.app.adapter, self.db, now)

    def test_registered_adapter_loads_and_a_failed_read_keeps_last_snapshot(self):
        response = [0, {"dhcp_leases": [
            {"hostname": "Fixture PC", "ipaddr": "192.0.2.3", "macaddr": "02:00:00:00:00:01"},
        ], "dhcp6_leases": [{"ip6addr": "2001:db8::2"}]}]
        self.assertEqual(set(self.sync(response, 1000)), {"dhcp_leases"})
        snapshot = self.app.get("/api/dhcp-leases", {})
        self.assertEqual(snapshot["last_good_ms"], 1000)
        self.assertEqual([item["ip"] for item in snapshot["leases"]], ["192.0.2.3", "2001:db8::2"])
        self.assertFalse(self.sync([0, {"dhcp_leases": []}], 2000)["dhcp_leases"]["ok"])
        self.assertEqual(self.app.get("/api/dhcp-leases", {}), snapshot)
        self.assertTrue(self.sync([0, {"dhcp_leases": [], "dhcp6_leases": []}], 3000)["dhcp_leases"]["ok"])
        self.assertEqual(self.app.get("/api/dhcp-leases", {}), {"last_good_ms": 3000, "leases": []})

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
        ]
        report = self.app.adapter.probe()
        self.assertEqual(report["verdict"], {"dhcp_leases": True})
        for private in ("private-device", "192.0.2.3", "fixture-password", SESSION):
            self.assertNotIn(private, json.dumps(report))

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
