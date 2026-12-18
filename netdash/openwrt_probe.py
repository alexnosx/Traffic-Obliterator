"""Read-only OpenWrt qualification over the router's LAN HTTPS interface."""

import argparse
import getpass
import hashlib
import http.client
import json
import re
import ssl
from contextlib import closing
from urllib.parse import quote, urlsplit

from .adapters.base import RouterError


class _PinnedContext(ssl.SSLContext):
    """Trust one certificate by its SHA-256 fingerprint.

    OpenWrt's default certificate is self-signed and names no address, so
    normal verification cannot pass. The check runs on every handshake,
    before any request is sent on the connection.
    """

    fingerprint = None

    def wrap_socket(self, *args, **kwargs):
        tls_socket = super().wrap_socket(*args, **kwargs)
        certificate = tls_socket.getpeercert(binary_form=True) or b""
        if hashlib.sha256(certificate).hexdigest() != self.fingerprint:
            tls_socket.close()
            raise RouterError("Router certificate fingerprint does not match")
        return tls_socket


def _pinned_context(value):
    # Browsers display fingerprints in upper case, with colons or spaces.
    fingerprint = re.sub(r"[:\s]", "", value).lower() if isinstance(value, str) else ""
    if not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
        raise RouterError("cert_sha256 must be the certificate's SHA-256 fingerprint: 64 hex digits.")
    context = _PinnedContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE  # the fingerprint check replaces it
    context.fingerprint = fingerprint
    return context


def _post(connection, path, request, content_type):
    try:
        connection.request("POST", path, request, {"Content-Type": content_type})
        response = connection.getresponse()
        body = response.read()
    except (OSError, http.client.HTTPException) as exc:
        connection.close()  # so the next request starts on a new connection
        # Never print request details or a server-supplied message.
        raise RouterError(type(exc).__name__) from None
    if response.status != 200:
        raise RouterError("HTTP %d" % response.status)
    try:
        return json.loads(body)
    except ValueError:
        raise RouterError("Invalid JSON response") from None


def _call(connection, session, object_name, method, params=None):
    request = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "call",
                          "params": [session, object_name, method, params or {}]})
    payload = _post(connection, "/ubus", request, "application/json")
    result = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(result, list) or not result or type(result[0]) is not int:
        raise RouterError("Unexpected JSON-RPC response")
    if result[0] != 0:
        raise RouterError("ubus status %d" % result[0])
    if len(result) != 2 or not isinstance(result[1], dict):
        raise RouterError("Missing ubus response data")
    return result[1]


def _login(connection, username, password):
    result = _call(connection, "0" * 32, "session", "login",
                   {"username": username, "password": password})
    session = result.get("ubus_rpc_session")
    if not isinstance(session, str) or not session:
        raise RouterError("Missing login session")
    return session


def _lease_rows(connection, session):
    leases = _call(connection, session, "luci-rpc", "getDHCPLeases")
    ipv4, ipv6 = leases.get("dhcp_leases"), leases.get("dhcp6_leases")
    if not isinstance(ipv4, list) or not isinstance(ipv6, list):
        raise RouterError("Missing DHCP lease lists")
    return ipv4, ipv6


def _nlbwmon(connection, session, arguments):
    """Run one read of the traffic counter, the way LuCI's own page does.
    Only "periods" and "download" are used: both read and change nothing."""
    command = quote("/usr/libexec/nlbwmon-action " + arguments, safe="")
    payload = _post(connection, "/cgi-bin/cgi-exec",
                    "sessionid=%s&command=%s" % (quote(session, safe=""), command),
                    "application/x-www-form-urlencoded")
    if not isinstance(payload, dict):
        raise RouterError("Unexpected traffic counter response")
    return payload


def _traffic_rows(connection, session):
    """The start of the current counting period, and its rows as dicts."""
    periods = _nlbwmon(connection, session, "periods").get("periods")
    if not isinstance(periods, list) or not all(isinstance(p, str) for p in periods):
        raise RouterError("Missing traffic periods")
    table = _nlbwmon(connection, session, "download -g family,mac,ip,layer7")
    columns, rows = table.get("columns"), table.get("data")
    if (not isinstance(columns, list) or not isinstance(rows, list)
            or not {"mac", "ip", "layer7", "rx_bytes", "tx_bytes"} <= set(map(str, columns))
            or any(not isinstance(row, list) or len(row) != len(columns) for row in rows)):
        raise RouterError("Unexpected traffic table")
    return (periods[0] if periods else ""), [dict(zip(columns, row)) for row in rows]


def _connection_rows(connection, session):
    rows = _call(connection, session, "luci", "getConntrackList").get("result")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise RouterError("Missing connection list")
    return rows


def _set_softflowd(connection, session, action):
    """The same request as the Start and Stop buttons in LuCI. The service
    name is fixed, so nothing else on the router can be started or stopped."""
    if action not in ("start", "stop"):
        raise ValueError(action)
    if _call(connection, session, "luci", "setInitAction",
             {"name": "softflowd", "action": action}).get("result") is not True:
        raise RouterError("the router could not %s it, is it installed?" % action)


def _softflowd_running(connection, session):
    processes = _call(connection, session, "luci", "getProcessList").get("result")
    if not isinstance(processes, list) or not all(isinstance(p, dict) for p in processes):
        raise RouterError("Missing process list")
    commands = (str(p.get("COMMAND") or "").split(" ")[0] for p in processes)
    return any(command.rsplit("/", 1)[-1] == "softflowd" for command in commands)


def qualify(connection, username, password):
    """Report available input shapes without exporting leases or login data."""
    errors = {}
    report = {"errors": errors}
    try:
        session = _login(connection, username, password)
    except RouterError as exc:
        errors["login"] = str(exc)
        return report

    try:
        board = _call(connection, session, "system", "board")
        release = board.get("release")
        if not isinstance(release, dict):
            raise RouterError("Missing firmware details")
        fields = {"model": board.get("model"), "version": release.get("version"),
                  "revision": release.get("revision")}
        report["board"] = {key: value for key, value in fields.items() if isinstance(value, str)}
    except RouterError as exc:
        errors["board"] = str(exc)

    try:
        ipv4, ipv6 = _lease_rows(connection, session)
        report["dhcp_leases"] = {"ipv4": len(ipv4), "ipv6": len(ipv6)}
    except RouterError as exc:
        errors["dhcp_leases"] = str(exc)

    try:
        wan = _call(connection, session, "network.interface.wan", "status")
        interface = wan.get("l3_device")
        if not isinstance(interface, str) or not interface:
            raise RouterError("No active device for logical interface wan")
        device = _call(connection, session, "network.device", "status", {"name": interface})
        stats = device.get("statistics")
        keys = ("rx_bytes", "tx_bytes")
        if not isinstance(stats, dict) or any(type(stats.get(key)) is not int
                                               or stats[key] < 0 for key in keys):
            raise RouterError("Missing WAN byte counters")
        report["wan"] = dict(interface=interface, **{key: stats[key] for key in keys})
    except RouterError as exc:
        errors["wan"] = str(exc)
    return report


def _connection_settings(router, ca_file, cert_sha256=None):
    try:
        origin = urlsplit(router)
        port = origin.port
    except ValueError:
        raise RouterError("Provide the router's HTTPS origin, with an optional port.") from None
    if (origin.scheme != "https" or not origin.hostname or origin.username is not None
            or origin.path not in ("", "/") or origin.query or origin.fragment):
        raise RouterError("Provide the router's HTTPS origin, with an optional port.")
    if cert_sha256 is not None:
        if ca_file is not None:
            raise RouterError("Use cert_sha256 or ca_file, not both.")
        tls = _pinned_context(cert_sha256)
    else:
        try:
            tls = ssl.create_default_context(cafile=ca_file)
        except OSError:
            raise RouterError("Could not load the router certificate trust file.") from None
    return {"host": origin.hostname, "port": port, "timeout": 10, "context": tls}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("router", help="HTTPS origin for the router's LAN interface")
    parser.add_argument("--username", required=True, help="OpenWrt RPC account")
    parser.add_argument("--ca-file", help="PEM trust file for a local router certificate")
    parser.add_argument("--cert-sha256", help="SHA-256 fingerprint of a self-signed certificate")
    args = parser.parse_args()
    try:
        settings = _connection_settings(args.router, args.ca_file, args.cert_sha256)
    except RouterError as exc:
        parser.error(str(exc))
    password = getpass.getpass("OpenWrt password: ")
    with closing(http.client.HTTPSConnection(**settings)) as connection:
        report = qualify(connection, args.username, password)
    print(json.dumps(report, indent=2))
    return int(bool(report["errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
