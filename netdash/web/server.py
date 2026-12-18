"""Local web server for the dashboard. It answers on 127.0.0.1 only, and
only requests addressed to 127.0.0.1 or localhost.

Run: python -m netdash.web.server   (or double-click "Open Dashboard.bat")
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .. import analysis, collector, store, survey
from ..adapters import load_adapter
from ..adapters.base import CAP_DEVICE_TRAFFIC, CAP_DHCP_LEASES
from ..config import DATA_DIR, load_config
from . import queries

PORT = 8377
STATIC = Path(__file__).resolve().parent / "static"
FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}


class App:
    """What a request needs: the database, the router adapter, and the
    outcome of the last sync this server ran."""

    def __init__(self, db, adapter, model=None):
        self.db = db
        self.adapter = adapter
        self.model = model
        self.lease_view = (CAP_DHCP_LEASES in adapter.capabilities
                           and adapter.capabilities <= {CAP_DHCP_LEASES, CAP_DEVICE_TRAFFIC})
        self.last_sync = None

    def sync(self) -> dict:
        now_ms = int(time.time() * 1000)
        self.last_sync = {"at_ms": now_ms,
                          "report": collector.sync(self.adapter, self.db, now_ms)}
        return self.last_sync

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
                return store.dhcp_lease_snapshot(self.db)
            if path == "/api/device-traffic" and CAP_DEVICE_TRAFFIC in self.adapter.capabilities:
                return queries.device_traffic(self.db)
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
        if path == "/api/analyze":
            return self._analyze(body)
        self._send(404)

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
    DATA_DIR.mkdir(exist_ok=True)
    app = App(store.open_db(DATA_DIR / adapter.database_name), adapter,
              analysis.Ollama(model) if model else None)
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
    print("Close this window to stop it.")
    show()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
