"""Read DHCP leases and traffic totals from the OpenWrt LAN management interface."""

import getpass
import http.client
import ipaddress
from contextlib import closing

from ..openwrt_probe import _connection_settings, _lease_rows, _login, _traffic_rows, qualify
from .base import (CAP_DEVICE_TRAFFIC, CAP_DHCP_LEASES, DeviceTraffic, DhcpLease, RouterAdapter,
                   RouterError)

NO_MAC = "00:00:00:00:00:00"  # nlbwmon could not match the address to a device


class OpenWrtAdapter(RouterAdapter):
    name = "openwrt"
    label = "OpenWrt"
    database_name = "netdash-openwrt.db"
    capabilities = frozenset({CAP_DHCP_LEASES, CAP_DEVICE_TRAFFIC})

    def __init__(self, config):
        super().__init__(config)
        self.username = config.get("username")
        if not isinstance(self.username, str) or not self.username.strip():
            raise SystemExit('config.json: OpenWrt needs a "username".')
        host, ca_file = config.get("host"), config.get("ca_file")
        if not isinstance(host, str) or (ca_file is not None and not isinstance(ca_file, str)):
            raise SystemExit('config.json: OpenWrt needs an HTTPS "host" and optional "ca_file".')
        try:
            self.settings = _connection_settings(host, ca_file, config.get("cert_sha256"))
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
            traffic = False
        else:
            check = {"purpose": "Traffic per device", "ok": True}
            try:
                check["count"] = len(self.get_device_traffic())
            except RouterError as exc:
                check.update(ok=False, error=str(exc))
            checks.append(check)
            traffic = check["ok"]
        return {"reachable": "login" not in errors,
                "verdict": {CAP_DHCP_LEASES: "dhcp_leases" in result, CAP_DEVICE_TRAFFIC: traffic},
                "checks": checks, "findings": {key: value for key, value in result.items()
                                               if key != "errors"}}

    def get_device_traffic(self):
        with closing(http.client.HTTPSConnection(**self.settings)) as connection:
            session = _login(connection, self.username, self.password)
            period_start, rows = _traffic_rows(connection, session)
        traffic = []
        for row in rows:
            mac, ip, service = row["mac"], row["ip"], row["layer7"]
            down, up = row["rx_bytes"], row["tx_bytes"]  # LuCI calls rx the download
            if (not isinstance(mac, str) or not isinstance(ip, str)
                    or not isinstance(service, (str, type(None)))
                    or any(type(n) is not int or n < 0 for n in (down, up))):
                raise RouterError("Invalid traffic row")
            mac = mac.lower()
            traffic.append(DeviceTraffic("" if mac == NO_MAC else mac, ip, service or "Other",
                                         up, down, period_start))
        return traffic

    def get_dhcp_leases(self):
        with closing(http.client.HTTPSConnection(**self.settings)) as connection:
            session = _login(connection, self.username, self.password)
            ipv4, ipv6 = _lease_rows(connection, session)
        leases = []
        for version, rows in ((4, ipv4), (6, ipv6)):
            for row in rows:
                value = row.get("ipaddr" if version == 4 else "ip6addr") if isinstance(row, dict) else None
                try:
                    ip = ipaddress.ip_interface(value) if isinstance(value, str) else None
                except ValueError:
                    raise RouterError("Invalid DHCP lease address") from None
                if ip is None or ip.version != version:
                    raise RouterError("Invalid DHCP lease address")
                # A router behind this one can lease a whole IPv6 prefix.
                # Keep its length; a single address is stored without one.
                address = ip.ip if ip.network.prefixlen == ip.max_prefixlen else ip
                hostname, mac = row.get("hostname", ""), row.get("macaddr", "")
                if not isinstance(hostname, str) or not isinstance(mac, str):
                    raise RouterError("Invalid DHCP lease metadata")
                leases.append(DhcpLease(str(address), hostname, mac.lower()))
        return leases
