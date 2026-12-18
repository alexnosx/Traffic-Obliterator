import http.client
import ipaddress
import json
import socket
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from netdash import netflow, store
from netdash.adapters.base import CAP_DHCP_LEASES, CAP_NETFLOW, DhcpLease, RouterError
from netdash.web import queries, server

HOUR = 3600 * 1000
DAY = 24 * HOUR
NOW = 500000 * HOUR + 1000
ROUTER, PHONE, LAPTOP = "02:00:00:00:00:01", "02:00:00:00:00:0a", "02:00:00:00:00:0b"
ADDRESS = {4: ((8, 4), (12, 4)), 6: ((27, 16), (28, 16))}
REST = ((1, 4), (7, 2), (11, 2), (4, 1), (56, 6), (57, 6))
TEMPLATE = {4: 1024, 6: 2048}


def message(*sets):
    body = b"".join(struct.pack("!HH", number, len(data) + 4) + data for number, data in sets)
    return struct.pack("!HHIII", 10, 16 + len(body), 0, 0, 0) + body


def template(version=4, rest=REST):
    fields = ADDRESS[version] + rest
    return 2, struct.pack("!HH", TEMPLATE[version], len(fields)) + b"".join(
        struct.pack("!HH", *field) for field in fields)


def flow(src, dst, size, src_mac, dst_mac, ports=(50000, 443), protocol=6):
    src, dst = ipaddress.ip_address(src), ipaddress.ip_address(dst)
    return TEMPLATE[src.version], (src.packed + dst.packed + struct.pack("!IHHB", size, *ports, protocol)
                                   + bytes.fromhex((src_mac + dst_mac).replace(":", "")))


def up(size, src="192.168.7.10", dst="203.0.113.7", mac=PHONE, **more):
    return flow(src, dst, size, mac, ROUTER, **more)


def down(size, src="203.0.113.7", dst="192.168.7.10", mac=PHONE, ports=(443, 50000), **more):
    return flow(src, dst, size, ROUTER, mac, ports=ports, **more)


class RecorderCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.db"
        self.db = store.open_db(self.path)
        self.addCleanup(self.db.close)
        self.recorder = netflow.Recorder("127.0.0.1", self.path, port=0)
        self.addCleanup(self.recorder.stop)
        self.router = SimpleNamespace(
            capabilities=frozenset({CAP_DHCP_LEASES, CAP_NETFLOW}), routine_policies=frozenset(),
            set_exporter=Mock(), exporter_running=Mock(return_value=False))
        self.app = server.App(self.db, self.router, recorder=self.recorder)
        waiting = patch.object(server, "LAST_RECORDS_SECONDS", 0.3)
        waiting.start()
        self.addCleanup(waiting.stop)

    def receive(self, *messages, now=NOW):
        for data in messages:
            self.recorder.receive(data, now)
        self.recorder.flush(self.db)

    def rows(self):
        return self.db.execute("SELECT device, remote_ip, protocol, port, bytes_up, bytes_down "
                               "FROM destinations ORDER BY hour_ms, bytes_up DESC").fetchall()


class NetflowTest(RecorderCase):
    def test_upload_and_download_are_added_up_per_device_address_and_port(self):
        self.receive(message(template(), up(100), down(5000), up(7, dst="203.0.113.8", ports=(1, 993))),
                     message(up(20), up(3, src="192.168.7.11", mac=LAPTOP, protocol=17)))
        self.assertEqual(self.rows(), [(PHONE, "203.0.113.7", "TCP", 443, 120, 5000),
                                       (PHONE, "203.0.113.8", "TCP", 993, 7, 0),
                                       (LAPTOP, "203.0.113.7", "UDP", 443, 3, 0)])

    def test_each_hour_has_its_own_total_and_later_writes_add_to_it(self):
        self.receive(message(template(), up(1)))
        self.receive(message(up(2)))
        self.receive(message(up(4)), now=NOW + HOUR)
        self.assertEqual([row[4] for row in self.rows()], [3, 4])

    def test_ipv6_devices_are_told_apart_by_the_routers_mac_address(self):
        here, there = "2001:db8:1:1::10", "2001:db8:ffff::9"
        self.receive(
            # Arrives before anything shows which MAC address is the router's.
            message(template(6), up(10, src=here, dst=there)),
            message(template(4), down(1)),
            message(down(90, src=there, dst=here),
                    up(5, src=here, dst="2001:db8:1:1::1"),               # the router itself
                    up(5, src=here, dst="ff02::fb"), up(5, src="fd00::2", dst="fd00:1::1"),
                    flow(here, "2001:db8:1:1::20", 5, PHONE, LAPTOP)))    # inside the home
        self.assertEqual(self.rows(), [(PHONE, there, "TCP", 443, 10, 90),
                                       (PHONE, "203.0.113.7", "TCP", 443, 0, 1)])

    def test_traffic_inside_the_home_is_left_out(self):
        self.receive(message(template(), up(5, dst="192.168.7.1"), up(5, dst="224.0.0.251"),
                             up(5, dst="255.255.255.255"), flow("10.0.0.1", "172.16.0.1", 5, PHONE, LAPTOP)))
        self.assertEqual(self.rows(), [])

    def test_records_that_arrive_before_their_template_are_kept(self):
        self.receive(message(up(100)), message(up(20)), message(template()))
        self.assertEqual(self.rows()[0][4], 120)

    def test_option_records_and_padding_are_skipped(self):
        options = 3, struct.pack("!HHHHHHH", 256, 2, 1, 143, 4, 305, 4)
        number, data = up(9)
        self.receive(message(options, (256, bytes(8)), template(), (number, data + bytes(3))))
        self.assertEqual([row[4] for row in self.rows()], [9])

    def test_damaged_packets_are_ignored(self):
        good = message(template(), up(100))
        for bad in (b"", b"\0", good[:30], good[:-3], b"\0\5" + good[2:],
                    good[:16] + struct.pack("!HH", 2, 0), message((2, struct.pack("!HH", 1024, 900)))):
            self.receive(bad)
        self.assertEqual((self.rows(), self.app.get("/api/destinations", {})["recordings"]), ([], []))
        self.receive(good)
        self.assertEqual(self.rows()[0][4], 100)

    def test_an_exporter_that_sends_no_mac_addresses_is_reported(self):
        number, data = up(9)
        self.receive(message(template(rest=REST[:4]), (number, data[:-12])))
        self.assertEqual(self.rows(), [])
        self.assertIn("tracking_level", self.app.get("/api/destinations", {})["error"])

    def test_the_times_with_data_are_kept_and_a_long_silence_starts_a_new_one(self):
        minute = 60 * 1000
        for now in (NOW, NOW + 4 * minute, NOW + 20 * minute):
            self.receive(message(template()), now=now)
        self.assertEqual(self.app.get("/api/destinations", {})["recordings"], [
            {"started_ms": NOW + 20 * minute, "ended_ms": NOW + 20 * minute},
            {"started_ms": NOW, "ended_ms": NOW + 4 * minute}])

    def test_a_busy_database_loses_nothing(self):
        self.recorder.receive(message(template(), up(100)), NOW)
        other = store.open_db(self.path)
        self.addCleanup(other.close)
        other.execute("PRAGMA busy_timeout = 0")
        self.db.execute("BEGIN IMMEDIATE")
        self.recorder.flush(other)
        self.db.rollback()
        self.recorder.flush(other)
        self.assertEqual(self.rows()[0][4], 100)

    def test_records_older_than_30_days_are_deleted(self):
        for age in (31, 29):
            self.receive(message(template(), up(age)), now=NOW - age * DAY)
        store.delete_old_destinations(self.db, NOW)
        self.assertEqual([row[4] for row in self.rows()], [29])
        self.assertEqual(len(self.app.get("/api/destinations", {})["recordings"]), 1)

    def test_a_sync_deletes_old_records(self):
        self.receive(message(template(), up(1)), now=HOUR)  # in 1970
        with patch("netdash.collector.sync", return_value={}):
            self.app.sync()
        self.assertEqual(self.rows(), [])

    def test_a_busy_database_does_not_stop_the_sync(self):
        other = store.open_db(self.path)
        self.addCleanup(other.close)
        self.db.execute("PRAGMA busy_timeout = 0")
        other.execute("BEGIN IMMEDIATE")  # another program is writing
        source = {"ok": True, "added": 0}
        with patch("netdash.collector.sync", side_effect=lambda *_: {"dhcp_leases": source}):
            report = self.app.sync()["report"]
            self.assertEqual(report["dhcp_leases"], source)
            self.assertFalse(report["destinations"]["ok"])
            self.assertIn("locked", report["destinations"]["error"])
            other.rollback()
            self.assertEqual(self.app.sync()["report"], {"dhcp_leases": source})
            # A router without NetFlow has nothing to delete.
            other.execute("BEGIN IMMEDIATE")
            self.app.recorder = None
            self.assertEqual(self.app.sync()["report"], {"dhcp_leases": source})

    def test_delete_removes_everything_including_what_is_not_saved_yet(self):
        self.receive(message(template(), up(100)))
        self.recorder.receive(message(up(20)), NOW)
        self.app.delete_destinations()
        self.recorder.flush(self.db)
        view = self.app.get("/api/destinations", {})
        self.assertEqual((view["devices"], view["recordings"]), ([], []))
        self.assertNotIn(b"203.0.113.7", self.path.read_bytes())
        self.receive(message(up(3)))  # a recording in progress goes on
        self.assertEqual(self.rows()[0][4], 3)

    def test_the_page_gets_destinations_by_device_and_the_largest_upload_first(self):
        with self.db:
            store.replace_dhcp_leases(self.db, [DhcpLease("192.168.7.10", "Invented phone", PHONE)])
        self.receive(message(template(), up(5), down(9000), up(50, src="192.168.7.11", mac=LAPTOP)))
        self.receive(message(up(6, protocol=1, ports=(0, 0))), now=NOW + HOUR)
        self.receive(message(up(10)), now=NOW + HOUR)
        view = self.app.get("/api/destinations", {})
        there = "203.0.113.7"
        self.assertEqual(view["devices"], [
            {"device": LAPTOP, "up": 50, "down": 0, "total": 1, "destinations": [
                {"remote_ip": there, "protocol": "TCP", "port": 443, "up": 50, "down": 0}]},
            {"device": "Invented phone", "up": 21, "down": 9000, "total": 2, "destinations": [
                {"remote_ip": there, "protocol": "TCP", "port": 443, "up": 15, "down": 9000},
                {"remote_ip": there, "protocol": "ICMP", "port": None, "up": 6, "down": 0}]}])
        self.assertFalse(view["on"])
        short = queries.destinations(self.db, limit=1)["devices"][1]
        self.assertEqual((short["up"], short["total"], len(short["destinations"])), (21, 2, 1))


class RecordingOverTheNetworkTest(RecorderCase):
    """The real socket and the real page server, on this computer only."""

    def setUp(self):
        super().setUp()
        self.httpd = server.make_server(self.app, port=0)
        thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        thread.start()
        for step in (thread.join, self.httpd.server_close, self.httpd.shutdown):
            self.addCleanup(step)

    def post(self, path, body):
        connection = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
        self.addCleanup(connection.close)
        connection.request("POST", path, json.dumps(body), {"Content-Type": "application/json"})
        response = connection.getresponse()
        return response.status, json.loads(response.read() or b"null")

    def send(self, data, port):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as out:
            out.sendto(data, ("127.0.0.1", port))

    def test_start_records_and_stop_ends_it(self):
        self.assertEqual(self.post("/api/recording", {"on": True})[0], 200)
        self.assertEqual(self.post("/api/recording", {"on": True})[0], 200)  # twice is harmless
        port = self.recorder.address[1]
        self.assertEqual(self.recorder.address[0], "127.0.0.1")
        self.send(message(template(), up(100)), port)
        deadline = time.time() + 5
        while not self.recorder.state()["last_packet_ms"] and time.time() < deadline:
            time.sleep(0.02)
        self.assertTrue(self.recorder.state()["on"])
        self.assertEqual(self.post("/api/recording", {"on": False})[0], 200)
        self.assertEqual([row[4] for row in self.rows()], [100])
        self.assertFalse(self.recorder.state()["on"])
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as again:
            again.bind(("127.0.0.1", port))  # the port is free again

    def test_the_button_starts_and_stops_the_exporter_and_nothing_else_does(self):
        with patch("netdash.collector.sync", return_value={}):
            self.app.sync()
        self.app.get("/api/destinations", {})
        self.router.set_exporter.assert_not_called()

        listening = []
        self.router.set_exporter.side_effect = lambda on: listening.append(self.recorder.state()["on"])
        self.post("/api/recording", {"on": True})
        self.assertEqual(self.router.set_exporter.call_args_list, [call(True)])

        def stop(on):  # the exporter sends what it still holds when it stops
            listening.append(self.recorder.state()["on"])
            self.send(message(template(), up(100)), self.recorder.address[1])
        self.router.set_exporter.side_effect = stop
        self.assertFalse(self.post("/api/recording", {"on": False})[1]["on"])
        self.assertEqual(self.router.set_exporter.call_args_list, [call(True), call(False)])
        self.assertEqual(listening, [True, True])  # never sends to a closed port
        self.assertEqual([row[4] for row in self.rows()], [100])

    def test_an_exporter_that_cannot_be_started_or_stopped_is_reported(self):
        self.router.set_exporter.side_effect = RouterError("ubus status 6")
        status, state = self.post("/api/recording", {"on": True})
        self.assertEqual((status, state["on"]), (200, True))  # it can still be started in LuCI
        self.assertIn("ubus status 6", state["error"])
        self.recorder.receive(message(template()), NOW)
        self.assertIsNone(self.app.get("/api/destinations", {})["error"])  # data arrives after all
        status, state = self.post("/api/recording", {"on": False})
        self.assertEqual((status, state["on"]), (200, False))
        self.assertIn("ubus status 6", state["error"])
        self.assertTrue(state["exporter_running"])
        self.router.set_exporter.side_effect = None
        state = self.post("/api/recording", {"on": False})[1]  # tried again
        self.assertEqual((state["error"], state["exporter_running"]), (None, False))

    def test_the_exporter_is_not_started_if_the_port_is_in_use(self):
        with patch.object(self.recorder, "start", side_effect=OSError):
            self.assertEqual(self.post("/api/recording", {"on": True})[0], 503)
        self.router.set_exporter.assert_not_called()

    def test_closing_stops_the_exporter_only_during_a_recording(self):
        self.app.close()
        self.router.set_exporter.assert_not_called()
        self.post("/api/recording", {"on": True})
        self.app.close()
        self.assertEqual(self.router.set_exporter.call_args_list, [call(True), call(False)])
        self.assertFalse(self.recorder.state()["on"])

    def test_the_console_says_to_stop_a_recording_before_closing_the_window(self):
        self.router.database_name, self.router.netflow_host = self.path.name, "127.0.0.1"
        page = Mock(serve_forever=Mock(side_effect=KeyboardInterrupt))
        for capabilities, expected in ((self.router.capabilities, True), (frozenset({CAP_DHCP_LEASES}), False)):
            self.router.capabilities = capabilities
            with patch.multiple(server, DATA_DIR=self.path.parent, is_running=Mock(return_value=False),
                                load_config=Mock(return_value={"router": {}}),
                                load_adapter=Mock(return_value=self.router),
                                make_server=Mock(return_value=page)), \
                    patch("netdash.collector.sync", return_value={}), \
                    patch.object(server.store, "open_db", return_value=self.db), \
                    patch("builtins.print") as printed:
                server.main(["--no-browser"])
            text = " ".join(str(line.args[0]) for line in printed.call_args_list)
            self.assertIn("lose this window", text)
            self.assertEqual("press Stop recording" in text, expected)

    def test_a_sync_finds_an_exporter_left_running(self):
        for answer, expected in ((True, True), (RouterError("away"), None), (False, False)):
            self.router.exporter_running = Mock(side_effect=[answer])
            with patch("netdash.collector.sync", return_value={}):
                self.app.sync()
            self.assertEqual(self.app.get("/api/destinations", {})["exporter_running"], expected)

    def test_data_from_another_address_is_ignored(self):
        self.recorder.start()
        self.recorder.router = "192.0.2.1"
        self.send(message(template(), up(100)), self.recorder.address[1])
        time.sleep(0.3)
        self.recorder.stop()
        self.assertEqual((self.rows(), self.recorder.state()["last_packet_ms"]), ([], None))

    def test_a_port_in_use_is_reported(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as taken:
            taken.bind(("127.0.0.1", 0))
            self.recorder.port = taken.getsockname()[1]
            status, body = self.post("/api/recording", {"on": True})
        self.assertEqual(status, 503)
        self.assertIn("UDP port", body["error"])
        self.assertFalse(self.recorder.state()["on"])

    def test_delete_and_bad_requests(self):
        self.receive(message(template(), up(100)))
        for body in ({}, {"on": 1}, [], "on"):
            self.assertEqual(self.post("/api/recording", body)[0], 400)
        self.assertEqual(self.post("/api/destinations/delete", {})[0], 200)
        self.assertEqual(self.rows(), [])

    def test_a_router_without_netflow_has_no_such_routes(self):
        self.app.recorder = None
        self.assertIsNone(self.app.get("/api/destinations", {}))
        for path, body in (("/api/recording", {"on": True}), ("/api/destinations/delete", {})):
            self.assertEqual(self.post(path, body)[0], 404)
