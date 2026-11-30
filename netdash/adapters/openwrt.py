"""Read DHCP leases from the OpenWrt LAN management interface."""

import getpass
import http.client
import ipaddress
from contextlib import closing

from ..openwrt_probe import _connection_settings, _lease_rows, _login, qualify
from .base import CAP_DHCP_LEASES, DhcpLease, RouterAdapter, RouterError


class OpenWrtAdapter(RouterAdapter):
    name = "openwrt"
    label = "OpenWrt"
    database_name = "netdash-openwrt.db"
    capabilities = frozenset({CAP_DHCP_LEASES})

    def __init__(self, config):
        super().__init__(config)
        self.username = config.get("username")
        if not isinstance(self.username, str) or not self.username.strip():
            raise SystemExit('config.json: OpenWrt needs a "username".')
        host, ca_file = config.get("host"), config.get("ca_file")
        if not isinstance(host, str) or (ca_file is not None and not isinstance(ca_file, str)):
            raise SystemExit('config.json: OpenWrt needs an HTTPS "host" and optional "ca_file".')
        try:
            self.settings = _connection_settings(host, ca_file)
        except RouterError as exc:
            raise SystemExit(str(exc)) from None
        self.password = getpass.getpass("OpenWrt password: ")

    def probe(self):
        with closing(http.client.HTTPSConnection(**self.settings)) as connection:
            result = qualify(connection, self.username, self.password)
        errors = result["errors"]
        checks = [{"purpose": label, "ok": key in result, "error": errors.get(key)}
                  for key, label in (("board", "Firmware"), ("dhcp_leases", "DHCP leases"),
                                     ("wan", "WAN counters"))]
        if "login" in errors:
            checks = [{"purpose": "OpenWrt login", "ok": False, "error": errors["login"]}]
        return {"reachable": "login" not in errors,
                "verdict": {CAP_DHCP_LEASES: "dhcp_leases" in result},
                "checks": checks, "findings": {key: value for key, value in result.items()
                                               if key != "errors"}}

    def get_dhcp_leases(self):
        with closing(http.client.HTTPSConnection(**self.settings)) as connection:
            session = _login(connection, self.username, self.password)
            ipv4, ipv6 = _lease_rows(connection, session)
        leases = []
        for version, rows in ((4, ipv4), (6, ipv6)):
            for row in rows:
                value = row.get("ipaddr" if version == 4 else "ip6addr") if isinstance(row, dict) else None
                try:
                    ip = ipaddress.ip_address(value) if isinstance(value, str) else None
                except ValueError:
                    raise RouterError("Invalid DHCP lease address") from None
                if ip is None or ip.version != version:
                    raise RouterError("Invalid DHCP lease address")
                hostname, mac = row.get("hostname", ""), row.get("macaddr", "")
                if not isinstance(hostname, str) or not isinstance(mac, str):
                    raise RouterError("Invalid DHCP lease metadata")
                leases.append(DhcpLease(str(ip), hostname, mac.lower()))
        return leases
