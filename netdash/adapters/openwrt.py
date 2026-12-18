"""Read DHCP leases, traffic totals and open connections from the OpenWrt LAN management interface."""

import getpass
import http.client
import ipaddress
from contextlib import closing

from .. import saved_login
from ..openwrt_probe import (_connection_rows, _connection_settings, _lease_rows, _login,
                             _set_softflowd, _softflowd_running, _traffic_rows, qualify)
from .base import (CAP_CONNECTIONS, CAP_DEVICE_TRAFFIC, CAP_DHCP_LEASES, CAP_NETFLOW, Connection,
                   DeviceTraffic, DhcpLease, RouterAdapter, RouterError)

REJECTED = "ubus status 6"  # permission denied: wrong user name or password
NO_MAC = "00:00:00:00:00:00"  # nlbwmon could not match the address to a device


class OpenWrtAdapter(RouterAdapter):
    name = "openwrt"
    label = "OpenWrt"
    database_name = "netdash-openwrt.db"
    capabilities = frozenset({CAP_DHCP_LEASES, CAP_DEVICE_TRAFFIC, CAP_CONNECTIONS, CAP_NETFLOW})

    def __init__(self, config):
        super().__init__(config)
        host, ca_file = config.get("host"), config.get("ca_file")
        if not isinstance(host, str) or (ca_file is not None and not isinstance(ca_file, str)):
            raise SystemExit('config.json: OpenWrt needs an HTTPS "host" and optional "ca_file".')
        try:
            self.settings = _connection_settings(host, ca_file, config.get("cert_sha256"))
        except RouterError as exc:
            raise SystemExit(str(exc)) from None
        self.netflow_host = self.settings["host"]
        self.login_file = saved_login.path_from(config.get("env_file"))
        self.username, self.password = self._find_login()

    def _login_error(self, username, password):
        try:
            with closing(http.client.HTTPSConnection(**self.settings)) as connection:
                _login(connection, username, password)
        except RouterError as exc:
            return str(exc)
        return None

    def _find_login(self):
        """The saved username and password. Whatever is missing, or was
        rejected by the router, is asked for."""
        username, password = saved_login.load(self.login_file)
        if password is not None:
            complete = username is not None
            username = username or self._ask_username()
            error = self._login_error(username, password)
            # Only a clear rejection discards it: the router may be away.
            if error != REJECTED:
                if error is None and not complete:
                    self._offer_to_save(username, password)
                return username, password
            print("The router rejected the saved login.")
        username = self._ask_username()
        password = getpass.getpass("OpenWrt password: ")
        error = self._login_error(username, password)
        if error is None:
            self._offer_to_save(username, password)
        else:
            print("Login failed (%s), so it was not saved."
                  % ("wrong username or password" if error == REJECTED else error))
        return username, password

    @staticmethod
    def _ask_username():
        return input("OpenWrt username: ").strip()

    def _offer_to_save(self, username, password):
        """Called only with a login that the router accepted."""
        try:
            answer = input("Save the username and password, %s, in %s? [y/N] " % (
                "encrypted for your Windows account" if saved_login.ENCRYPTS else "as plain text",
                self.login_file))
        except EOFError:
            return
        if answer.strip().lower() not in ("y", "yes"):
            return
        try:
            saved_login.save(self.login_file, username, password)
            print("Login saved. Delete that file to be asked again.")
        except OSError as exc:
            print("Could not save the login (%s)." % type(exc).__name__)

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

    def get_connections(self):
        with closing(http.client.HTTPSConnection(**self.settings)) as connection:
            rows = _connection_rows(connection, _login(connection, self.username, self.password))
        connections = []
        for row in rows:
            try:
                # The router writes IPv6 in its long form.
                ip, remote_ip = (str(ipaddress.ip_address(row[key])) for key in ("src", "dst"))
                protocol = row["layer4"]
                # Not every protocol has a port, and not every connection is counted.
                port, size = (int(row.get(key) or 0) for key in ("dport", "bytes"))
            except (KeyError, TypeError, ValueError):
                raise RouterError("Invalid connection row") from None
            if not isinstance(protocol, str) or port < 0 or size < 0:
                raise RouterError("Invalid connection row")
            connections.append(Connection(ip, remote_ip, protocol.upper(), port or None, size or None))
        return connections

    def set_exporter(self, on):
        with closing(http.client.HTTPSConnection(**self.settings)) as connection:
            _set_softflowd(connection, _login(connection, self.username, self.password),
                           "start" if on else "stop")

    def exporter_running(self):
        with closing(http.client.HTTPSConnection(**self.settings)) as connection:
            return _softflowd_running(connection, _login(connection, self.username, self.password))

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
