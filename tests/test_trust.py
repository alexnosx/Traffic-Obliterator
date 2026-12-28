"""The API key goes only to the router the user trusted.

These tests use real TLS connections to a small server on this computer.
It records every byte a client sends after the encrypted connection is
up, so "the key was not sent" is checked at the receiving end. The two
certificates in tests/certs were made for these tests and protect
nothing."""
import contextlib
import io
import json
import socket
import ssl
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from netdash import collector, config, probe, store, trust
from netdash.adapters.base import RouterError, WrongRouter
from netdash.adapters.unifi import UniFiAdapter
from netdash.web import server

CERTS = Path(__file__).parent / "certs"
KEY = "SECRET-KEY-456"
ANSWER = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
          b"Content-Length: 2\r\nConnection: close\r\n\r\n[]")


class FakeRouter:
    """Answers every request with an empty list, over TLS. With
    replaced_after, another device takes its place after that many
    requests, as when a laptop changes network in the middle of a run."""

    def __init__(self, certificate, port=0, replaced_after=None):
        self.received = b""             # by the first device
        self.received_by_other = b""    # by the one that took its place
        self.requests = 0
        self.replaced_after = replaced_after
        self.context = self.tls(certificate)
        self.other_context = self.tls("other_router.pem")
        self.listener = socket.create_server(("127.0.0.1", port))
        self.port = self.listener.getsockname()[1]
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    @staticmethod
    def tls(certificate):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(CERTS / certificate))
        return context

    def serve(self):
        while True:
            try:
                raw, _ = self.listener.accept()
            except OSError:
                return
            try:
                raw.settimeout(5)
                replaced = self.replaced_after is not None and self.requests >= self.replaced_after
                context = self.other_context if replaced else self.context
                with context.wrap_socket(raw, server_side=True) as client:
                    data = client.recv(65536)
                    if replaced:
                        self.received_by_other += data
                    else:
                        self.received += data
                    if data:
                        self.requests += 1
                        client.sendall(ANSWER)
            except OSError:
                pass

    def close(self):
        # Wake the accept call, which closing alone does not do on Linux.
        with contextlib.suppress(OSError):
            self.listener.shutdown(socket.SHUT_RDWR)
        self.listener.close()
        self.thread.join(5)


class TrustTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / "data"
        for patch in (mock.patch.object(config, "DATA_DIR", self.data),
                      mock.patch.object(probe, "DATA_DIR", self.data),
                      mock.patch.object(collector, "DATA_DIR", self.data),
                      mock.patch.object(server, "DATA_DIR", self.data)):
            patch.start()
            self.addCleanup(patch.stop)

    def router(self, certificate="home_router.pem", port=0):
        router = FakeRouter(certificate, port)
        self.addCleanup(router.close)
        return router

    def adapter(self, port, **settings):
        return UniFiAdapter({"host": "https://127.0.0.1:%d" % port, "api_key": KEY, **settings})

    def run_with_answer(self, call, answer):
        """Run call as if the user typed answer. None: nobody can answer.
        Returns (what was printed, the message it stopped with or None)."""
        out, stopped = io.StringIO(), None
        asked = mock.Mock(return_value=answer)
        with mock.patch.object(trust, "can_ask", return_value=answer is not None), \
                mock.patch("builtins.input", asked), contextlib.redirect_stdout(out):
            try:
                call()
            except SystemExit as exc:
                stopped = str(exc)
        self.questions = asked.call_count
        # input() is replaced, so its question is added to what was printed.
        return out.getvalue() + "".join(c.args[0] for c in asked.call_args_list), stopped

    def trusted_home(self):
        """The home router, trusted. Returns the port it answered on."""
        home = FakeRouter("home_router.pem")
        self.run_with_answer(self.adapter(home.port).ensure_trusted, "yes")
        home.close()
        return home.port


class FirstConnectionTest(TrustTest):
    def test_the_question_comes_before_the_key(self):
        router = self.router()
        printed, stopped = self.run_with_answer(self.adapter(router.port).ensure_trusted, "yes")
        self.assertIsNone(stopped)
        self.assertEqual(self.questions, 1)
        self.assertIn("Your API key has not been sent yet", printed)
        self.assertEqual(router.received, b"")

    def test_after_yes_the_key_is_sent_and_nothing_is_asked_again(self):
        router = self.router()
        self.run_with_answer(self.adapter(router.port).ensure_trusted, "Yes ")
        later = self.adapter(router.port)
        _, stopped = self.run_with_answer(later.ensure_trusted, "no")
        self.assertEqual((stopped, self.questions), (None, 0))
        self.assertEqual(later.get_devices(), [])
        self.assertIn(KEY.encode(), router.received)

    def test_any_other_answer_stops_and_sends_nothing(self):
        for answer in ("", "no", "y"):
            with self.subTest(answer=answer):
                router = self.router()
                adapter = self.adapter(router.port)
                _, stopped = self.run_with_answer(adapter.ensure_trusted, answer)
                self.assertIn("API key was not sent", stopped)
                self.assertRaises(WrongRouter, adapter.get_devices)
                self.assertEqual(router.received, b"")

    def test_when_nobody_can_answer_nothing_is_sent(self):
        router = self.router()
        _, stopped = self.run_with_answer(self.adapter(router.port).ensure_trusted, None)
        self.assertIn(trust.CONNECTION_TEST, stopped)
        self.assertEqual((self.questions, router.received), (0, b""))

    def test_a_request_without_the_question_sends_nothing(self):
        router = self.router()
        self.assertRaises(WrongRouter, self.adapter(router.port).get_devices)
        self.assertEqual(router.received, b"")

    def test_an_unreadable_trust_file_asks_again(self):
        router = self.router()
        self.data.mkdir()
        (self.data / trust.FILE_NAME).write_text("{broken", encoding="utf-8")
        self.assertRaises(WrongRouter, self.adapter(router.port).get_devices)
        self.run_with_answer(self.adapter(router.port).ensure_trusted, "yes")
        self.assertEqual(self.adapter(router.port).get_devices(), [])


class OtherRouterTest(TrustTest):
    """The home router is trusted. Then another device answers at the
    same address, as on another network."""

    def setUp(self):
        super().setUp()
        self.port = self.trusted_home()
        self.other = self.router("other_router.pem", self.port)

    def test_the_start_stops_and_sends_nothing(self):
        _, stopped = self.run_with_answer(self.adapter(self.port).ensure_trusted, "yes")
        self.assertIn("This is not the router you trusted", stopped)
        self.assertEqual((self.questions, self.other.received), (0, b""))

    def test_every_request_checks_again(self):
        # A laptop that moves to another network with the dashboard open.
        self.assertRaises(WrongRouter, self.adapter(self.port).get_devices)
        self.assertEqual(self.other.received, b"")

    def test_a_sync_stops_once_with_one_clear_message(self):
        db = store.open_db(":memory:")
        self.addCleanup(db.close)
        report = collector.sync(self.adapter(self.port), db, 1_800_000_000_000)
        self.assertEqual(list(report), ["router"])
        self.assertFalse(report["router"]["ok"])
        self.assertTrue(report["router"]["error"].startswith("This is not the router you trusted"))
        self.assertIsNone(store.last_good(db, "devices"))
        self.assertEqual(self.other.received, b"")

    def test_replacing_needs_the_exact_words(self):
        for answer in ("yes", "", "trust"):
            with self.subTest(answer=answer):
                adapter = self.adapter(self.port)
                _, stopped = self.run_with_answer(lambda: adapter.ensure_trusted(replace=True), answer)
                self.assertIn("API key was not sent", stopped)
                self.assertRaises(WrongRouter, adapter.get_devices)
        self.assertEqual(self.other.received, b"")

    def test_replacing_shows_both_fingerprints_and_then_works(self):
        adapter = self.adapter(self.port)
        printed, stopped = self.run_with_answer(
            lambda: adapter.ensure_trusted(replace=True), " Trust new router")
        self.assertIsNone(stopped)
        for name in ("home_router.pem", "other_router.pem"):
            pem = (CERTS / name).read_text(encoding="ascii")
            der = ssl.PEM_cert_to_DER_cert(pem[:pem.index("-----BEGIN PRIVATE KEY")])
            self.assertIn(trust.readable(trust.fingerprint(der)), printed)
        self.assertEqual(adapter.get_devices(), [])


class EntryPointsTest(TrustTest):
    """The dashboard, the connection test and the command line sync."""

    def setUp(self):
        super().setUp()
        self.port = self.trusted_home()
        self.other = self.router("other_router.pem", self.port)
        path = self.data.parent / "config.json"
        path.write_text(json.dumps({"router": {
            "adapter": "unifi", "host": "https://127.0.0.1:%d" % self.port,
            "api_key": KEY}}), encoding="utf-8")
        patch = mock.patch.object(config, "CONFIG_PATH", path)
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_command_line_sync_stops(self):
        _, stopped = self.run_with_answer(collector.main, "yes")
        self.assertIn("This is not the router you trusted", stopped)
        self.assertEqual(self.other.received, b"")

    def test_the_dashboard_stops_before_it_opens(self):
        with mock.patch.object(server, "is_running", return_value=False), \
                mock.patch.object(server, "make_server") as made, \
                mock.patch.object(server.webbrowser, "open") as opened:
            _, stopped = self.run_with_answer(lambda: server.main([]), "yes")
        self.assertIn("This is not the router you trusted", stopped)
        self.assertEqual((made.call_count, opened.call_count), (0, 0))
        self.assertEqual(self.other.received, b"")

    def test_only_the_connection_test_offers_a_new_router(self):
        printed, stopped = self.run_with_answer(probe.main, "no")
        self.assertIn(trust.REPLACE_WORDS, printed)
        self.assertIn("API key was not sent", stopped)
        self.assertEqual(self.other.received, b"")


class ChangedDuringTheRunTest(TrustTest):
    """The home router answers the first check, then another device does."""

    def test_the_dashboard_does_not_open_when_the_first_sync_meets_another_device(self):
        home = FakeRouter("home_router.pem", replaced_after=1)
        self.addCleanup(home.close)
        adapter = self.adapter(home.port)
        self.run_with_answer(adapter.ensure_trusted, "yes")
        with mock.patch.object(server, "is_running", return_value=False), \
                mock.patch.object(server, "load_config", return_value={"router": {}}), \
                mock.patch.object(server, "load_adapter", return_value=adapter), \
                mock.patch.object(server, "make_server") as made, \
                mock.patch.object(server.webbrowser, "open") as opened:
            _, stopped = self.run_with_answer(lambda: server.main([]), "yes")
        self.assertIn("This is not the router you trusted", stopped or "")
        self.assertIn(KEY.encode(), home.received)
        self.assertEqual(home.received_by_other, b"")
        self.assertEqual(opened.call_count, 0)
        made.return_value.serve_forever.assert_not_called()
        made.return_value.server_close.assert_called_once_with()
        (self.data / "netdash.db").unlink()  # Windows refuses while it is open

    def test_the_connection_test_does_not_succeed_when_the_last_lookup_meets_another_device(self):
        adapter = self.adapter(1)

        def answer(method, path, body=None, timeout=20):
            if "offset=" in path:  # only the lookup of all application names
                raise WrongRouter(trust.WRONG_ROUTER)
            return 200, {"data": [{"id": 1, "name": "App"}]}, ""

        with mock.patch.object(adapter, "_request", answer), \
                mock.patch.object(adapter, "ensure_trusted"), \
                mock.patch.object(probe, "load_config", return_value={"router": {}}), \
                mock.patch.object(probe, "load_adapter", return_value=adapter):
            _, stopped = self.run_with_answer(probe.main, "yes")
        self.assertIn("This is not the router you trusted", stopped or "")
        self.assertFalse((self.data / "probe_result.json").exists())

    def test_code_that_tolerates_router_errors_cannot_swallow_a_wrong_router(self):
        self.assertFalse(issubclass(WrongRouter, RouterError))


class NormalCertificateCheckTest(TrustTest):
    def test_verify_tls_keeps_the_normal_check_and_asks_nothing(self):
        router = self.router()
        adapter = self.adapter(router.port, verify_tls=True)
        self.run_with_answer(adapter.ensure_trusted, "yes")
        self.assertEqual(self.questions, 0)
        status, _, error = adapter._request("GET", "/x")
        self.assertIsNone(status)
        self.assertIn("CERTIFICATE_VERIFY_FAILED", error)
        self.assertEqual(router.received, b"")


class NoRouterTest(TrustTest):
    def test_no_answer_is_an_ordinary_failure_not_a_wrong_router(self):
        port = self.trusted_home()  # closed again: nothing answers there now
        adapter = self.adapter(port)
        _, stopped = self.run_with_answer(adapter.ensure_trusted, "yes")
        self.assertIsNone(stopped)
        status, _, error = adapter._request("GET", "/x", timeout=5)
        self.assertIsNone(status)
        self.assertNotIn("trusted", error)


if __name__ == "__main__":
    unittest.main()
