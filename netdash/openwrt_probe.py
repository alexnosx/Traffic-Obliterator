"""Read-only OpenWrt qualification over the router's LAN HTTPS interface."""

import argparse
import getpass
import http.client
import json
import ssl
from contextlib import closing
from urllib.parse import urlsplit

from .adapters.base import RouterError


def _call(connection, session, object_name, method, params=None):
    request = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "call",
                          "params": [session, object_name, method, params or {}]})
    try:
        connection.request("POST", "/ubus", request, {"Content-Type": "application/json"})
        response = connection.getresponse()
        body = response.read()
    except (OSError, http.client.HTTPException) as exc:
        # Never print request details or a server-supplied message.
        raise RouterError(type(exc).__name__) from None
    if response.status != 200:
        raise RouterError("HTTP %d" % response.status)
    try:
        payload = json.loads(body)
    except ValueError:
        raise RouterError("Invalid JSON response") from None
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


def _connection_settings(router, ca_file):
    try:
        origin = urlsplit(router)
        port = origin.port
    except ValueError:
        raise RouterError("Provide the router's HTTPS origin, with an optional port.") from None
    if (origin.scheme != "https" or not origin.hostname or origin.username is not None
            or origin.path not in ("", "/") or origin.query or origin.fragment):
        raise RouterError("Provide the router's HTTPS origin, with an optional port.")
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
    args = parser.parse_args()
    try:
        settings = _connection_settings(args.router, args.ca_file)
    except RouterError as exc:
        parser.error(str(exc))
    password = getpass.getpass("OpenWrt password: ")
    with closing(http.client.HTTPSConnection(**settings)) as connection:
        report = qualify(connection, args.username, password)
    print(json.dumps(report, indent=2))
    return int(bool(report["errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
