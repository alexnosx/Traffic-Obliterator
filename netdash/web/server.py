"""Local web server for the dashboard. It answers on 127.0.0.1 only, and
only requests addressed to 127.0.0.1 or localhost.

Run: python -m netdash.web.server   (or double-click "Open Dashboard.bat")
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .. import analysis, collector, netflow, store, survey
from ..adapters import load_adapter
from ..adapters.base import CAP_CONNECTIONS, CAP_DEVICE_TRAFFIC, CAP_DHCP_LEASES, CAP_NETFLOW, RouterError
from ..config import DATA_DIR, load_config
from . import queries

PORT = 8377
STATIC = Path(__file__).resolve().parent / "static"
FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}


LAST_RECORDS_SECONDS = 3  # for what the exporter sends when it stops


def read_names(config: dict) -> dict:
    """The "names" in config.json: a label per MAC or IP address."""
    names = config.get("names", {})
    if not isinstance(names, dict) or not all(isinstance(n, str) and n.strip() for n in names.values()):
        raise SystemExit('In config.json, "names" must give each MAC or IP address a name, '
                         'for example {"02:00:00:00:00:01": "Desktop"}.')
    return {address.strip().lower(): name.strip() for address, name in names.items()}


class App:
    """What a request needs: the database, the router adapter, and the
    outcome of the last sync this server ran."""

    def __init__(self, db, adapter, model=None, recorder=None, names=None):
        self.db = db
        self.adapter = adapter
        self.model = model
        self.names = names or {}  # labels from config.json, see read_names
        self.recorder = recorder  # only for a router that sends NetFlow
        self.lease_view = (CAP_DHCP_LEASES in adapter.capabilities
                           and adapter.capabilities <= {CAP_DHCP_LEASES, CAP_DEVICE_TRAFFIC,
                                                        CAP_CONNECTIONS, CAP_NETFLOW})
        self.last_sync = None
        self.exporter_running = None  # None if not known
        self.exporter_error = None

    def sync(self) -> dict:
        now_ms = int(time.time() * 1000)
        report = collector.sync(self.adapter, self.db, now_ms)
        if self.recorder:
            try:
                with self.db:
                    store.delete_old_destinations(self.db, now_ms)
            except sqlite3.Error as exc:  # busy or read-only: the next sync tries again
                report["destinations"] = {"ok": False, "added": 0, "error":
                                          "Old records were not deleted (%s)" % exc}
            try:
                self.exporter_running = self.adapter.exporter_running()
            except RouterError:
                self.exporter_running = None
        self.last_sync = {"at_ms": now_ms, "report": report}
        return self.last_sync

    def recording(self) -> dict:
        state = self.recorder.state()
        # Data that arrives proves that the exporter was started after all.
        problem = None if state["on"] and state["last_packet_ms"] else self.exporter_error
        return dict(state, error=state["error"] or problem, exporter_running=self.exporter_running)

    def record(self, on: bool) -> dict:
        """The recording button. Listens first and stops listening last,
        because the exporter sends what it still holds when it stops.
        Raises OSError if this computer cannot listen."""
        if on:
            self.recorder.start()
        try:
            self.adapter.set_exporter(on)
        except RouterError as exc:
            self.exporter_error = ("softflowd could not be %s (%s). Try it in LuCI, under System > Startup."
                                   % ("started" if on else "stopped", exc))
            self.exporter_running = None if on else True
        else:
            self.exporter_error, self.exporter_running = None, on
            if not on and self.recorder.state()["on"]:
                time.sleep(LAST_RECORDS_SECONDS)
        if not on:
            self.recorder.stop()
        return self.recording()

    def close(self) -> None:
        """The app ends: a recording in progress ends with it."""
        if self.recorder and self.recorder.state()["on"]:
            self.record(False)

    def delete_destinations(self) -> None:
        self.recorder.delete_all(self.db)

    def report_seen(self, receipt) -> dict:
        """The page finished showing the report that carried this receipt.
        Only a receipt the server could have issued is accepted."""
        if type(receipt) is not int or not 0 <= receipt <= store.latest_flag(self.db):
            return None
        with self.db:
            survey.mark_seen(self.db, receipt, int(time.time() * 1000))
        return {"seen": store.last_seen(self.db)[0]}

    def get(self, path: str, query: dict):
        now_ms = int(time.time() * 1000)
        routine = self.adapter.routine_policies
        if path == "/api/status":
            return dict(queries.status(self.db), app="netdash", now_ms=now_ms,
                        last_sync=self.last_sync)
        if self.lease_view:
            if path == "/api/dhcp-leases":
                return queries.dhcp_leases(self.db, self.names)
            if path == "/api/device-traffic" and CAP_DEVICE_TRAFFIC in self.adapter.capabilities:
                return queries.device_traffic(self.db, self.names)
            if path == "/api/connections" and CAP_CONNECTIONS in self.adapter.capabilities:
                return queries.connections(self.db, self.names)
            if path == "/api/destinations" and self.recorder:
                return dict(queries.destinations(self.db, self.names), **self.recording())
            return None
        if path == "/api/overview":
            return queries.overview(self.db, now_ms, routine)
        if path == "/api/devices":
            return queries.devices(self.db, now_ms)
        if path == "/api/device":
            return queries.device(self.db, query.get("mac", [""])[0], now_ms, routine)
        if path == "/api/blocked":
            return queries.blocked(self.db, now_ms, routine)
        if path == "/api/report":
            return dict(survey.report(self.db, now_ms),
                        coverage=queries.coverage(self.db, now_ms),
                        **({"analysis_model": self.model.model} if self.model else {}))
        return None


class _Handler(BaseHTTPRequestHandler):
    app = None  # set by make_server

    def _own_names(self) -> tuple:
        port = self.server.server_address[1]
        return "127.0.0.1:%d" % port, "localhost:%d" % port

    def _send(self, status: int, body: bytes = b"", content_type: str = "") -> None:
        self.send_response(status)
        if content_type:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        # The page loads its script and style from this server and from
        # nowhere else, runs no inline script, and cannot be shown inside
        # another site's page.
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, payload, status=200) -> None:
        self._send(status, json.dumps(payload).encode(), "application/json")

    def do_GET(self):
        if self.headers.get("Host") not in self._own_names():
            return self._send(403)
        url = urlsplit(self.path)
        if url.path in FILES:
            name, content_type = FILES[url.path]
            body = (STATIC / name).read_bytes()
            if url.path == "/" and self.app.lease_view:
                body = body.replace(b"<body>", b'<body data-inventory="dhcp-leases">', 1)
            return self._send(200, body, content_type)
        payload = self.app.get(url.path, parse_qs(url.query))
        if payload is None:
            return self._send(404)
        self._json(payload)

    def do_POST(self):
        # A length that is not a small whole number is refused before
        # anything is read, so a bad request cannot hold the server.
        length = self.headers.get("Content-Length") or "0"
        if not length.isdigit() or int(length) > 10000:
            return self._send(400)
        body = self.rfile.read(int(length))
        names = self._own_names()
        # A page on another site can make the browser send a request
        # here. It cannot fake the Origin, and it cannot send JSON.
        origin = self.headers.get("Origin")
        if self.headers.get("Host") not in names or (
                origin is not None and origin not in ["http://" + n for n in names]):
            return self._send(403)
        if self.headers.get("Content-Type") != "application/json":
            return self._send(415)
        path = urlsplit(self.path).path
        if path == "/api/sync":
            return self._json(self.app.sync())
        if path == "/api/report/seen":
            try:
                result = self.app.report_seen(json.loads(body)["receipt"])
            except (ValueError, KeyError, TypeError):
                result = None
            return self._send(400) if result is None else self._json(result)
        if self.app.recorder and path == "/api/recording":
            return self._record(body)
        if self.app.recorder and path == "/api/destinations/delete":
            self.app.delete_destinations()
            return self._json({})
        if path == "/api/analyze":
            return self._analyze(body)
        self._send(404)

    def _record(self, body):
        try:
            on = json.loads(body)["on"]
        except (ValueError, KeyError, TypeError, RecursionError):
            on = None
        if not isinstance(on, bool):
            return self._send(400)
        try:
            self._json(self.app.record(on))
        except OSError as exc:
            self._json({"error": "Could not listen for the router on UDP port %d (%s)."
                        % (self.app.recorder.port, type(exc).__name__)}, 503)

    def _analyze(self, body):
        try:
            flag_id = json.loads(body)["flag_id"]
        except (ValueError, KeyError, TypeError, RecursionError):
            flag_id = None
        if type(flag_id) is not int or not 0 < flag_id < 2**63:
            return self._json({"error": "Invalid flag ID."}, 400)
        if self.app.model is None:
            return self._json({"error": "Flag analysis is disabled. Configure an Ollama model first."}, 503)
        try:
            result = analysis.analyze(self.app.db, flag_id, self.app.model)
        except analysis.OllamaUnavailable as exc:
            return self._json({"error": str(exc)}, 503)
        except analysis.InvalidAnswer:
            return self._json({"error": "The model did not return a valid analysis after two attempts."}, 502)
        if result is None:
            return self._json({"error": "Flag not found."}, 404)
        return self._json(result)

    def log_message(self, *args):
        pass


class _Server(HTTPServer):
    # Requests are handled one at a time, so the database needs no lock.
    # A second dashboard must fail to bind instead of sharing the port.
    allow_reuse_address = False

    def handle_error(self, request, client_address):
        # A browser that gave up on a request is not a fault.
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)


def make_server(app: App, port: int = PORT) -> HTTPServer:
    return _Server(("127.0.0.1", port), type("Handler", (_Handler,), {"app": app}))


def is_running(port: int = PORT, timeout: float = 15) -> bool:
    """True if a dashboard already answers on the port."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open("http://127.0.0.1:%d/api/status" % port, timeout=timeout) as reply:
            return json.load(reply).get("app") == "netdash"
    except Exception:
        return False


def wait_until_running(port: int = PORT, seconds: float = 120,
                       probe_timeout: float = 15) -> bool:
    """A dashboard holds its port while its first sync runs, which can
    take a minute. Wait for it to answer before calling the port taken."""
    deadline = time.time() + seconds
    while True:
        if is_running(port, min(probe_timeout, max(0.1, deadline - time.time()))):
            return True
        if time.time() >= deadline:
            return False
        time.sleep(0.5)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    url = "http://127.0.0.1:%d/" % PORT
    show = (lambda: None) if "--no-browser" in argv else (lambda: webbrowser.open(url))
    if is_running():
        print("The dashboard is already running. Opening it.")
        show()
        return 0
    config = load_config()
    adapter = load_adapter(config["router"])
    settings = config.get("analysis", {})
    model = settings.get("model", "") if isinstance(settings, dict) else None
    if not isinstance(model, str):
        raise SystemExit('In config.json, "analysis" must hold a "model" string.')
    model = model.strip()
    names = read_names(config)
    DATA_DIR.mkdir(exist_ok=True)
    database = DATA_DIR / adapter.database_name
    app = App(store.open_db(database), adapter, analysis.Ollama(model) if model else None,
              netflow.Recorder(adapter.netflow_host, database)
              if CAP_NETFLOW in adapter.capabilities else None, names)
    try:
        httpd = make_server(app)
    except OSError:
        print("The dashboard is still starting. Waiting for it ...")
        if wait_until_running():
            show()
            return 0
        print("Port %d is in use by another program. Close it and try again." % PORT)
        return 1
    print("Reading the router ...")
    for line in collector.describe(app.sync()["report"]):
        print(line)
    print("\nDashboard: %s" % url)
    if app.recorder:
        # Windows ends the app with its window, before it can stop the exporter.
        print("If you are recording, press Stop recording on the page first. Then close this window.")
    else:
        print("Close this window to stop it.")
    show()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
