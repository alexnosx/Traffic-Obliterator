"""Ubiquiti UniFi adapter (UniFi OS consoles: Dream Router, Dream Machine,
Cloud Gateway, Express).

Read-only. Every request here is a query; nothing changes router settings.
Authentication is a local API key created in the UniFi Network app under
Integrations, sent in the X-API-KEY header.
"""
from __future__ import annotations

import json
import ssl
import time
import urllib.error
import urllib.request
from typing import Any, Iterable, List, Optional, Tuple

from .. import trust
from .base import (CAP_APP_USAGE, CAP_BACKFILL, CAP_BLOCKED, CAP_DEVICES,
                   AppUsage, Device, Flow, RouterAdapter, RouterError, WrongRouter)

BANDS = {"ng": "2.4", "na": "5", "6e": "6"}
PLACEHOLDER = "PASTE_YOUR_API_KEY_HERE"   # as in config.example.json
# Category names the router gets wrong. Checked 2026-11-17 on Network
# 11.0.99: category 28 holds only AI services (ChatGPT, Claude, DeepSeek,
# Perplexity, Grok, Poe, NotebookLM, Midjourney, Suno). The fix applies
# only while the router still uses that exact name.
CATEGORY_FIXES = {(28, "TopSites-Adult"): "AI assistants"}
DIRECTIONS = {"outgoing": "out", "incoming": "in"}


def _shape(value: Any, depth: int = 0) -> Any:
    """Structure of a response without its content."""
    if isinstance(value, dict):
        if depth >= 5:
            return "{...}"
        return {k: _shape(v, depth + 1) for k, v in list(value.items())[:80]}
    if isinstance(value, list):
        return {"_list_len": len(value),
                "_item": _shape(value[0], depth + 1) if value else None}
    return type(value).__name__


def _sample(value: Any, depth: int = 0) -> Any:
    """A small, trimmed excerpt of a response."""
    if isinstance(value, dict):
        if depth >= 6:
            return "{...}"
        return {k: _sample(v, depth + 1) for k, v in list(value.items())[:80]}
    if isinstance(value, list):
        return [_sample(v, depth + 1) for v in value[:2]]
    if isinstance(value, str) and len(value) > 120:
        return value[:120] + "..."
    return value


def _count(value: Any) -> Optional[int]:
    if isinstance(value, list):
        return len(value)
    if isinstance(value, dict):
        for key in ("data", "flows", "clients", "client_usage_by_app"):
            if isinstance(value.get(key), list):
                return len(value[key])
    return None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the API key to another address. Refuse it."""

    def redirect_request(self, *args, **kwargs):
        return None


class UniFiAdapter(RouterAdapter):
    name = "unifi"
    label = "Ubiquiti UniFi (UniFi OS consoles)"
    # As measured on a Dream Router 7, which logs blocked flows only.
    capabilities = frozenset({CAP_DEVICES, CAP_APP_USAGE, CAP_BLOCKED, CAP_BACKFILL})
    # The router's own built-in rules (internal type PREDEFINED_FIREWALL_RULE):
    # stray packets from closed connections, and internet probes aimed at
    # the router. Rules the owner creates are never routine. Owner's
    # decision, 2026-11-17.
    routine_policies = frozenset({"Block Invalid Traffic", "Block All Traffic"})

    def __init__(self, config: dict):
        super().__init__(config)
        self._names = None
        host = str(config.get("host", "")).strip().rstrip("/")
        if not host:
            raise SystemExit('config.json: "host" is empty.')
        if host.startswith("http://"):
            raise SystemExit('config.json: "host" must start with https://. '
                             "The API key is never sent over plain http.")
        if not host.startswith("https://"):
            host = "https://" + host
        self.host = host
        self.base = host + "/proxy/network"
        self.site = config.get("site", "default")
        if config.get("api_key", "") in ("", PLACEHOLDER):
            raise SystemExit("No API key yet. Open config.json and replace %s with "
                             "the key from your router." % PLACEHOLDER)
        self.api_key = config["api_key"]
        # UniFi consoles ship with a self-signed certificate. Unless the
        # user asks for the normal check, the key goes only to a router
        # whose certificate the user confirmed.
        self.verify_tls = bool(config.get("verify_tls"))
        # The router is on the LAN: always connect directly, never via a proxy.
        self._opener = urllib.request.build_opener(
            _NoRedirect,
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=ssl.create_default_context())
            if self.verify_tls else trust.TrustedHTTPSHandler(),
        )

    def ensure_trusted(self, replace: bool = False) -> None:
        if not self.verify_tls:
            trust.ensure(self.host, replace)

    def _request(self, method: str, path: str, body: Any = None,
                 timeout: int = 20) -> Tuple[Optional[int], Any, str]:
        status, payload, error = self._send(method, path, body, timeout)
        # Whatever the other end answered, the key never goes into an
        # error text, which is printed and saved.
        return status, payload, error.replace(self.api_key, "[key]")

    def _send(self, method: str, path: str, body: Any,
              timeout: int) -> Tuple[Optional[int], Any, str]:
        data = None
        headers = {"X-API-KEY": self.api_key, "Accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data,
                                     headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
                status = resp.status
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            return exc.code, None, detail or exc.reason
        except WrongRouter:
            raise
        except Exception as exc:  # unreachable host, timeout, TLS failure
            return None, None, "%s: %s" % (type(exc).__name__, exc)
        try:
            return status, json.loads(raw), ""
        except ValueError:
            return status, None, "Not JSON: " + raw[:200]

    def _get(self, method: str, path: str, body: Any = None) -> Any:
        """A query that must succeed. A failure is never returned as empty."""
        status, payload, error = self._request(method, path, body, timeout=60)
        if payload is None or status is None or not 200 <= status < 300:
            raise RouterError("%s %s failed: %s" % (
                method, path.split("?")[0], error or "HTTP %s" % status))
        return payload

    @staticmethod
    def _rows(payload: Any, key: Optional[str] = None) -> list:
        """The list an answer must carry. An answer with another shape is
        a failure, never an empty answer."""
        rows = payload if key is None else (
            payload.get(key) if isinstance(payload, dict) else None)
        if not isinstance(rows, list):
            raise RouterError("The router's answer has an unexpected shape%s." % (
                "" if key is None else ': no "%s" list' % key))
        return rows

    def get_devices(self) -> List[Device]:
        site = self.site
        remembered = self._rows(self._get(
            "GET", "/v2/api/site/%s/clients/history?withinHours=8760" % site))
        active = self._rows(self._get("GET", "/v2/api/site/%s/clients/active" % site))
        devices = {}
        for online, clients in ((False, remembered), (True, active)):
            for c in clients:
                devices[c["mac"]] = Device(
                    mac=c["mac"],
                    name=c.get("display_name") or c.get("name") or c.get("hostname") or "",
                    ip=c.get("ip") or c.get("last_ip") or "",
                    vendor=c.get("oui") or "",
                    kind=c.get("model_name") or "",
                    link="wired" if c.get("is_wired") else "wifi",
                    band=BANDS.get(c.get("radio"), ""),
                    signal_dbm=c.get("signal"),
                    online=online,
                    first_seen_ms=(c.get("first_seen") or 0) * 1000,
                    last_seen_ms=(c.get("last_seen") or 0) * 1000)
        return list(devices.values())

    def get_app_usage(self, since_ms: int, until_ms: int) -> List[AppUsage]:
        payload = self._get(
            "GET", "/v2/api/site/%s/traffic?start=%d&end=%d&includeUnidentified=true"
            % (self.site, since_ms, until_ms))
        apps, categories = self._app_names()
        rows = []
        for client in self._rows(payload, "client_usage_by_app"):
            mac = client["client"]["mac"]
            for u in self._rows(client, "usage_by_app"):
                key = (u["category"] << 16) + u["application"]
                rows.append(AppUsage(
                    device_mac=mac, app_key=str(key),
                    app=apps.get(key) or "Unknown app %d" % key,
                    category=categories.get(u["category"], ""),
                    bytes_up=u["bytes_transmitted"],
                    bytes_down=u["bytes_received"],
                    activity_seconds=u.get("activity_seconds", 0),
                    start_ms=since_ms, end_ms=until_ms))
        return rows

    def _app_names(self) -> Tuple[dict, dict]:
        """App and category names, read once per run."""
        if self._names is None:
            apps = self._dpi_names()
            if not apps:
                raise RouterError("The router returned an empty app name list.")
            categories = self._rows(
                self._get("GET", "/integration/v1/dpi/categories?limit=200"), "data")
            self._names = (apps, {c["id"]: CATEGORY_FIXES.get((c["id"], c["name"]), c["name"])
                                  for c in categories})
        return self._names

    def get_flows(self, since_ms: int, until_ms: int) -> Iterable[Flow]:
        path = "/v2/api/site/%s/traffic-flows" % self.site
        page = 0
        while True:
            payload = self._get("POST", path, {
                "timestampFrom": since_ms, "timestampTo": until_ms,
                "pageNumber": page, "pageSize": 200})
            for row in self._rows(payload, "data"):
                yield self._flow(row)
            more = payload.get("has_next")
            if not isinstance(more, bool):
                raise RouterError("The router's answer does not say whether "
                                  "more flows follow.")
            if not more:
                break
            page += 1

    def _flow(self, row: dict) -> Flow:
        # The router names the sides source and destination. The record
        # wants the local device and the remote side.
        incoming = row.get("direction") == "incoming"
        source, destination = row.get("source") or {}, row.get("destination") or {}
        local, remote = (destination, source) if incoming else (source, destination)
        # bytes_rx is what the router received from the source side.
        traffic = row.get("traffic_data") or {}
        from_source, to_source = traffic.get("bytes_rx", 0), traffic.get("bytes_tx", 0)
        domains = remote.get("domains") or []
        # A flow can carry several rules. One the owner created must not
        # hide behind a routine one.
        rules = [p.get("name", "") for p in row.get("policies") or []]
        policy = next((r for r in rules if r not in self.routine_policies),
                      rules[0] if rules else "")
        return Flow(
            flow_id=row["id"], ts_ms=row["time"], device_mac=local.get("mac", ""),
            dest_host=domains[0] if domains and isinstance(domains[0], str) else "",
            dest_ip=remote.get("ip", ""), dest_port=remote.get("port"),
            protocol=(row.get("protocol") or "").lower(),
            service=(row.get("service") or "").lower(),
            country=remote.get("region", ""),
            bytes_up=to_source if incoming else from_source,
            bytes_down=from_source if incoming else to_source,
            direction=DIRECTIONS.get(row.get("direction"), "local"),
            action=row["action"],
            policy=policy,
            count=row.get("count", 1))

    def probe(self) -> dict:
        now = int(time.time() * 1000)
        day_ago = now - 24 * 3600 * 1000
        site = self.site
        checks = []

        def run(check_id, purpose, method, path, body=None):
            started = time.time()
            status, payload, error = self._request(method, path, body)
            ok = status is not None and 200 <= status < 300 and payload is not None
            checks.append({
                "id": check_id, "purpose": purpose, "method": method,
                "path": path, "status": status, "ok": ok,
                "elapsed_ms": int((time.time() - started) * 1000),
                "count": _count(payload) if ok else None,
                "shape": _shape(payload) if ok else None,
                "sample": _sample(payload) if ok else None,
                "error": error,
            })
            return payload if ok else None

        run("official_info", "Official API reachable, app version",
            "GET", "/integration/v1/info")
        sites = run("official_sites", "Official API: sites",
                    "GET", "/integration/v1/sites")
        site_id = None
        if isinstance(sites, dict) and sites.get("data"):
            site_id = sites["data"][0].get("id")
        if site_id:
            run("official_clients", "Official API: connected devices",
                "GET", "/integration/v1/sites/%s/clients?limit=200" % site_id)
            run("official_devices", "Official API: UniFi hardware",
                "GET", "/integration/v1/sites/%s/devices" % site_id)
        run("flows", "Per-device destinations (the Flows page)",
            "POST", "/v2/api/site/%s/traffic-flows" % site, {})
        usage = run("app_usage", "Per-device usage by application (the Activity page)",
            "GET", "/v2/api/site/%s/traffic?start=%d&end=%d&includeUnidentified=true"
            % (site, day_ago, now))
        run("clients_active", "Internal API: active devices with details",
            "GET", "/v2/api/site/%s/clients/active" % site)
        run("clients_history", "Internal API: devices seen in last 24h",
            "GET", "/v2/api/site/%s/clients/history?withinHours=24" % site)
        run("classic_clients", "Classic API: connected devices",
            "GET", "/api/s/%s/stat/sta" % site)
        run("classic_client_dpi", "Classic API: per-device app totals",
            "GET", "/api/s/%s/stat/stadpi" % site)
        run("classic_site_dpi", "Classic API: site app totals",
            "GET", "/api/s/%s/stat/sitedpi" % site)

        # What the plain checks cannot show: one flow of each kind, how
        # far back the flow history goes, and names for the app numbers.
        findings = {}
        flow_samples = {}
        kinds = {}
        flows_path = "/v2/api/site/%s/traffic-flows" % site
        first = run("flows_page", "Flows: newest page, 500 requested",
                    "POST", flows_path, {"pageNumber": 0, "pageSize": 500})
        if first and first.get("data"):
            for row in first["data"]:
                kind = "%s/%s" % (row.get("direction"), row.get("action"))
                kinds[kind] = kinds.get(kind, 0) + 1
                flow_samples.setdefault(kind, _sample(row))
            findings["Flows in total"] = "%s%s" % (
                first.get("total_element_count"),
                " or more" if first.get("or_more") else "")
            findings["Flow page size returned"] = len(first["data"])
            findings["Flows by kind, newest page"] = kinds
            last_number = first.get("total_page_count", 1) - 1
            last = run("flows_last_page", "Flows: oldest page",
                       "POST", flows_path,
                       {"pageNumber": last_number, "pageSize": 500})
            times = [row["time"] for row in (last or {}).get("data") or []
                     if row.get("time")]
            if times:
                findings["Flow history (hours)"] = round(
                    (now - min(times)) / 3600000.0, 1)
                findings["Flow paging honored"] = (
                    last.get("page_number") == last_number)

        run("dpi_categories", "Official API: app category names",
            "GET", "/integration/v1/dpi/categories?limit=200")
        if run("dpi_applications", "Official API: app names",
               "GET", "/integration/v1/dpi/applications?limit=200") and usage:
            try:
                names = self._dpi_names()
            except RouterError:
                names = {}
        else:
            names = {}
        if names:
            pairs = sorted({(a.get("application"), a.get("category"))
                            for a in usage.get("total_usage_by_app") or []})
            plain = [names.get(app) for app, cat in pairs]
            compound = [names.get((cat << 16) + app) for app, cat in pairs]
            findings["App names"] = (
                "%d apps in use: %d named by app id, %d by category+app id "
                "(catalog has %d)" % (
                    len(pairs), sum(1 for n in plain if n),
                    sum(1 for n in compound if n), len(names)))
            findings["App name examples"] = [
                [app, cat, p, c]
                for (app, cat), p, c in zip(pairs, plain, compound)][:5]

        by_id = {c["id"]: c for c in checks}

        def good(check_id):
            c = by_id.get(check_id)
            return bool(c and c["ok"])

        reachable = any(c["status"] is not None for c in checks)
        return {
            "adapter": self.name,
            "host": self.host,
            "ran_at_ms": now,
            "reachable": reachable,
            "verdict": {
                "devices": good("official_clients") or good("clients_active")
                           or good("classic_clients"),
                # The endpoint answering is not enough: some routers
                # log blocked flows only.
                "flows": any(not kind.endswith("/blocked") for kind in kinds),
                "blocked_flows": good("flows"),
                "app_usage": good("app_usage") or good("classic_client_dpi"),
            },
            "findings": findings,
            "flow_samples": flow_samples,
            "checks": checks,
        }

    def _dpi_names(self) -> dict:
        """App id -> name, from the official API's application list."""
        names = {}
        while len(names) < 20000:
            payload = self._get(
                "GET", "/integration/v1/dpi/applications?limit=200&offset=%d"
                % len(names))
            rows = self._rows(payload, "data")
            if not rows:
                break
            before = len(names)
            for row in rows:
                names[row.get("id")] = row.get("name")
            if len(names) == before:
                break
        return names
