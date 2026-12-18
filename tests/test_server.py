import contextlib
import http.client
import http.server
import io
import json
import threading
import unittest
from unittest.mock import Mock

from netdash import analysis, store
from netdash.adapters.base import Device
from netdash.web import server
from tests.test_analysis import answer
from tests.test_collector import FakeAdapter


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.db = store.open_db(":memory:")
        self.addCleanup(self.db.close)
        self.adapter = FakeAdapter()
        self.app = server.App(self.db, self.adapter)
        self.httpd = server.make_server(self.app, port=0)
        self.port = self.httpd.server_address[1]
        thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def request(self, method, path, headers=None, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(connection.close)
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        raw = response.read()
        is_json = "json" in (response.getheader("Content-Type") or "")
        return response, json.loads(raw) if is_json else raw

    def post_sync(self, **headers):
        headers.setdefault("Content-Type", "application/json")
        return self.request("POST", "/api/sync", headers=headers, body="{}")

    def test_status_names_the_app(self):
        response, body = self.request("GET", "/api/status")
        self.assertEqual((response.status, body["app"]), (200, "netdash"))

    def test_a_request_for_another_host_name_is_refused(self):
        response, _ = self.request("GET", "/api/status", {"Host": "evil.example"})
        self.assertEqual(response.status, 403)

    def test_localhost_is_accepted_as_a_host_name(self):
        response, _ = self.request("GET", "/api/status",
                                   {"Host": "localhost:%d" % self.port})
        self.assertEqual(response.status, 200)

    def test_overview_is_served_as_json(self):
        response, body = self.request("GET", "/api/overview")
        self.assertEqual(response.status, 200)
        self.assertEqual(len(body["timeline"]), 7 * 24)

    def test_an_unknown_path_is_not_found(self):
        response, _ = self.request("GET", "/etc/passwd")
        self.assertEqual(response.status, 404)

    def test_an_unknown_device_is_not_found(self):
        response, _ = self.request("GET", "/api/device?mac=zz:zz")
        self.assertEqual(response.status, 404)

    def test_a_known_device_is_served(self):
        self.post_sync()
        response, body = self.request("GET", "/api/device?mac=aa:aa")
        self.assertEqual((response.status, body["device"]["name"]), (200, "TV"))

    def test_the_page_is_served_and_allows_no_scripts_from_elsewhere(self):
        response, body = self.request("GET", "/")
        self.assertEqual(response.status, 200)
        self.assertIn("text/html", response.getheader("Content-Type"))
        self.assertEqual(response.getheader("Content-Security-Policy"),
                         "default-src 'self'; frame-ancestors 'none'")
        self.assertIn(b"app.js", body)

    def test_the_script_and_the_style_sheet_are_served(self):
        for path, kind in (("/app.js", "javascript"), ("/style.css", "css")):
            response, _ = self.request("GET", path)
            self.assertEqual(response.status, 200)
            self.assertIn(kind, response.getheader("Content-Type"))

    def test_sync_runs_a_sync_and_reports_it(self):
        response, body = self.post_sync()
        self.assertEqual(response.status, 200)
        self.assertTrue(body["report"]["devices"]["ok"])
        self.assertEqual(store.counts(self.db)["devices"], 1)

    def test_the_last_sync_stays_visible_in_status(self):
        self.post_sync()
        _, body = self.request("GET", "/api/status")
        self.assertTrue(body["last_sync"]["report"]["flows"]["ok"])
        self.assertEqual(sorted(body["last_good"]), ["app_usage", "devices", "flows"])

    def test_a_failed_sync_is_visible_in_status_with_its_reason(self):
        self.adapter.break_flows_after = 0
        self.post_sync()
        _, body = self.request("GET", "/api/status")
        flows = body["last_sync"]["report"]["flows"]
        self.assertFalse(flows["ok"])
        self.assertIn("router stopped answering", flows["error"])
        self.assertNotIn("flows", body["last_good"])

    def test_sync_asked_for_by_another_site_is_refused_and_does_not_run(self):
        response, _ = self.post_sync(Origin="http://evil.example")
        self.assertEqual(response.status, 403)
        self.assertEqual(self.adapter.flow_ranges, [])

    def test_sync_sent_as_a_plain_form_is_refused_and_does_not_run(self):
        response, _ = self.post_sync(**{"Content-Type": "text/plain"})
        self.assertEqual(response.status, 415)
        self.assertEqual(self.adapter.flow_ranges, [])

    def test_sync_from_the_page_itself_is_accepted(self):
        response, _ = self.post_sync(Origin="http://127.0.0.1:%d" % self.port)
        self.assertEqual(response.status, 200)

    def test_a_second_server_cannot_start_on_the_same_port(self):
        with self.assertRaises(OSError):
            server.make_server(self.app, port=self.port)

    def test_a_running_dashboard_is_recognised(self):
        self.assertTrue(server.is_running(self.port))

    def post_seen(self, body, **headers):
        headers.setdefault("Content-Type", "application/json")
        return self.request("POST", "/api/report/seen", headers=headers, body=body)

    def test_the_report_is_served_with_its_coverage(self):
        response, body = self.request("GET", "/api/report")
        self.assertEqual(response.status, 200)
        self.assertEqual(sorted(body), ["coverage", "new", "receipt", "recent", "since_ms",
                                        "summaries"])

    def test_a_shown_report_is_remembered(self):
        self.post_sync()
        self.adapter.get_devices = lambda: [Device(mac="aa:aa", name="TV"),
                                            Device(mac="aa:bb", name="Watch")]
        self.post_sync()
        _, report = self.request("GET", "/api/report")
        self.assertEqual(len(report["new"]), 1)
        response, _ = self.post_seen(json.dumps({"receipt": report["receipt"]}))
        self.assertEqual(response.status, 200)
        _, again = self.request("GET", "/api/report")
        self.assertEqual((again["new"], again["since_ms"] is not None), ([], True))

    def test_the_flag_returned_by_report_can_be_analyzed(self):
        self.post_sync()
        self.adapter.get_devices = lambda: [Device(mac="aa:aa", name="TV"),
                                            Device(mac="aa:bb", name="Watch")]
        self.post_sync()
        client = analysis.Ollama("local:latest")
        client._request = Mock(side_effect=[{"model_info": {"general.architecture": "test"}},
                                          {"message": {"content": json.dumps(answer("device"))}}])
        self.app.model = client
        _, report = self.request("GET", "/api/report")
        self.assertEqual(report["analysis_model"], "local:latest")
        flag_id = report["new"][0]["flag_id"]
        body = json.dumps({"flag_id": flag_id})
        headers = {"Content-Type": "application/json"}
        foreign = dict(headers, Origin="http://evil.example")
        response, _ = self.request("POST", "/api/analyze", foreign, body)
        self.assertEqual(response.status, 403)
        client._request.assert_not_called()

        response, result = self.request("POST", "/api/analyze", headers, body)
        self.assertEqual(response.status, 200)
        self.assertEqual(result["evidence"]["device"]["name"], "Watch")
        self.assertEqual(result["answer"], answer("device"))
        self.assertEqual(result["prompt_version"], analysis.PROMPT_VERSION)
        path, payload = client._request.call_args.args
        self.assertEqual(path, "/api/chat")
        self.assertFalse(payload["stream"])
        self.assertEqual(json.loads(payload["messages"][1]["content"]), result["evidence"])

        response, again = self.request("POST", "/api/analyze", headers, body)
        self.assertEqual((response.status, again), (200, result))
        self.assertEqual(client._request.call_count, 2)

    def test_analyze_refuses_invalid_flags_and_a_disabled_model(self):
        headers = {"Content-Type": "application/json"}
        response, body = self.request("POST", "/api/analyze", headers, '{"flag_id": true}')
        self.assertEqual((response.status, body["error"]), (400, "Invalid flag ID."))
        response, _ = self.request("POST", "/api/analyze", headers, '{"flag_id": 1}')
        self.assertEqual(response.status, 503)

    def test_a_receipt_the_server_never_issued_is_refused(self):
        _, report = self.request("GET", "/api/report")
        response, _ = self.post_seen(json.dumps({"receipt": report["receipt"] + 1}))
        self.assertEqual(response.status, 400)

    def test_a_seen_request_without_a_valid_receipt_is_refused(self):
        for body in ("{}", "not json", '{"receipt": "soon"}', '{"receipt": true}',
                     '{"receipt": -1}', '{"receipt": %d}' % 10 ** 30, '[]'):
            response, _ = self.post_seen(body)
            self.assertEqual(response.status, 400, body)

    def test_a_bad_body_length_is_refused_without_waiting_for_a_body(self):
        for length in ("-5", "abc", "99999999"):
            response, _ = self.request("POST", "/api/report/seen", headers={
                "Content-Type": "application/json", "Content-Length": length}, body="")
            self.assertEqual(response.status, 400, length)

    def test_a_seen_request_from_another_site_is_refused(self):
        response, _ = self.post_seen(json.dumps({"receipt": 0}), Origin="http://evil.example")
        self.assertEqual(response.status, 403)
        _, report = self.request("GET", "/api/report")
        self.assertIsNone(report["since_ms"])

    def test_devices_are_served_with_their_coverage(self):
        response, body = self.request("GET", "/api/devices")
        self.assertEqual((response.status, sorted(body)), (200, ["coverage", "devices"]))

    def errors_printed_for(self, error):
        printed = io.StringIO()
        with contextlib.redirect_stderr(printed):
            try:
                raise error
            except type(error):
                self.httpd.handle_error(None, ("127.0.0.1", 1))
        return printed.getvalue()

    def test_a_browser_that_gave_up_is_not_reported_as_a_crash(self):
        self.assertEqual(self.errors_printed_for(ConnectionAbortedError("gone")), "")

    def test_a_real_fault_in_a_request_is_still_reported(self):
        self.assertIn("ZeroDivisionError", self.errors_printed_for(ZeroDivisionError("bug")))


class StartingDashboardTest(unittest.TestCase):
    """A second launch while the first is still reading the router."""

    def test_a_dashboard_that_is_still_starting_is_waited_for(self):
        db = store.open_db(":memory:")
        self.addCleanup(db.close)
        httpd = server.make_server(server.App(db, FakeAdapter()), port=0)
        self.addCleanup(httpd.server_close)
        port = httpd.server_address[1]
        # Bound but not answering yet, as during the first sync.
        starter = threading.Timer(1.5, httpd.serve_forever)
        starter.start()
        self.addCleanup(starter.join)
        self.addCleanup(httpd.shutdown)
        self.assertTrue(server.wait_until_running(port, seconds=10, probe_timeout=0.5))

    def test_another_program_is_not_waited_for_beyond_the_limit(self):
        self.assertFalse(server.wait_until_running(1, seconds=1, probe_timeout=0.2))


class ForeignPortTest(unittest.TestCase):
    def test_another_program_on_the_port_is_not_taken_for_the_dashboard(self):
        class Other(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"hi")

            def log_message(self, *args):
                pass

        other = http.server.HTTPServer(("127.0.0.1", 0), Other)
        thread = threading.Thread(target=other.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(other.server_close)
        self.addCleanup(other.shutdown)
        self.assertFalse(server.is_running(other.server_address[1]))


if __name__ == "__main__":
    unittest.main()
