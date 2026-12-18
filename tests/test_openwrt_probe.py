import hashlib
import http.client
import io
import json
import unittest
from unittest.mock import Mock, patch

from netdash.adapters.base import RouterError
from netdash.openwrt_probe import _connection_settings, qualify


SESSION = "f" * 32


def raw_reply(payload, status=200):
    response = io.BytesIO(json.dumps(payload).encode())
    response.status = status
    return response


def reply(result, status=200):
    return raw_reply({"jsonrpc": "2.0", "id": 1, "result": result}, status)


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

    def test_one_slow_answer_does_not_fail_the_checks_after_it(self):
        def answer(result):
            body = json.dumps({"result": result}).encode()
            return io.BytesIO(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
        slow = Mock()
        slow.readline.side_effect = TimeoutError
        tcp_socket = Mock()
        tcp_socket.makefile.side_effect = [
            answer([0, {"ubus_rpc_session": SESSION}]), slow,
            answer([0, {"dhcp_leases": [], "dhcp6_leases": []}]),
            answer([0, {"l3_device": "wan"}]),
            answer([0, {"statistics": {"rx_bytes": 100, "tx_bytes": 20}}]),
        ]
        with patch("socket.create_connection", return_value=tcp_socket):
            report = qualify(http.client.HTTPConnection("192.0.2.1"), "user", "test-password")
        self.assertEqual(report["errors"], {"board": "TimeoutError"})
        self.assertEqual(report["dhcp_leases"], {"ipv4": 0, "ipv6": 0})


class CertificateFingerprintTest(unittest.TestCase):
    CERTIFICATE = b"fixture certificate"
    FINGERPRINT = hashlib.sha256(CERTIFICATE).hexdigest()

    def qualify(self, fingerprint):
        tls_socket = Mock()
        tls_socket.getpeercert.return_value = self.CERTIFICATE
        tls_socket.makefile.return_value = io.BytesIO(
            b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
        settings = _connection_settings("https://192.0.2.1", None, fingerprint)
        with patch("socket.create_connection"), \
                patch("ssl.SSLContext.wrap_socket", return_value=tls_socket):
            report = qualify(http.client.HTTPSConnection(**settings), "user", "test-password")
        return report, tls_socket

    def test_another_certificate_is_refused_before_the_password_is_sent(self):
        report, tls_socket = self.qualify("0" * 64)
        self.assertIn("fingerprint", report["errors"]["login"])
        tls_socket.sendall.assert_not_called()
        tls_socket.close.assert_called()

    def test_the_matching_certificate_is_accepted_as_a_browser_displays_it(self):
        displayed = ":".join(self.FINGERPRINT[i:i + 2] for i in range(0, 64, 2)).upper()
        for fingerprint in (self.FINGERPRINT, displayed):
            report, tls_socket = self.qualify(fingerprint)
            self.assertEqual(report, {"errors": {"login": "HTTP 403"}})
            tls_socket.sendall.assert_called()

    def test_unusable_fingerprint_settings_are_rejected(self):
        for fingerprint in ("", "abc", "g" * 64, 5):
            with self.assertRaisesRegex(RouterError, "cert_sha256"):
                _connection_settings("https://192.0.2.1", None, fingerprint)
        with self.assertRaisesRegex(RouterError, "not both"):
            _connection_settings("https://192.0.2.1", "router.pem", self.FINGERPRINT)
