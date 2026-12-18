"""What the page shows, read from the database. Everything covers the
last 7 days of closed hours; "day" is the last 24 of them.

`routine` is the set of block policies the router adapter declares as
routine noise, so the page can fold them away."""
from __future__ import annotations

import ipaddress
from typing import Optional

from .. import store

HOUR = 3600 * 1000
DAY = 24 * HOUR
WEEK = 7 * DAY
PRIVATE_IPV4 = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]


def _top(now_ms: int) -> int:
    return now_ms // HOUR * HOUR  # start of the hour still in progress


def _known_hours(db, start: int, top: int) -> set:
    """Hours with data: read from the router, or holding rows."""
    return store.synced_hours(db, start, top) | {row[0] for row in db.execute(
        "SELECT DISTINCT window_start_ms FROM app_usage "
        "WHERE window_start_ms >= ? AND window_end_ms <= ?", (start, top))}


def coverage(db, now_ms: int) -> dict:
    """How many of the last 24 and 168 closed hours have data. A total
    over hours without data is not a total, and the page says so."""
    top = _top(now_ms)
    known = _known_hours(db, top - WEEK, top)
    return {"day": sum(1 for hour in known if hour >= top - DAY), "week": len(known)}


def _timeline(db, now_ms: int, mac: Optional[str] = None) -> list:
    top = _top(now_ms)
    start = top - WEEK
    known = _known_hours(db, start, top)
    where, args = ("AND mac = ?", [mac]) if mac else ("", [])
    sums = {row[0]: row[1:] for row in db.execute(
        "SELECT window_start_ms, SUM(bytes_down), SUM(bytes_up) FROM app_usage "
        "WHERE window_start_ms >= ? AND window_end_ms <= ? %s GROUP BY 1" % where,
        [start, top] + args)}
    return [{"t": hour, "down": sums.get(hour, (0, 0))[0], "up": sums.get(hour, (0, 0))[1],
             "known": hour in known} for hour in range(start, top, HOUR)]


def _traffic(db, now_ms: int, span: int, group: str) -> dict:
    """{group value: {"down": n, "up": n}} over the last `span` of closed hours."""
    top = _top(now_ms)
    return {row[0]: {"down": row[1], "up": row[2]} for row in db.execute(
        "SELECT %s, SUM(bytes_down), SUM(bytes_up) FROM app_usage "
        "WHERE window_start_ms >= ? AND window_end_ms <= ? GROUP BY 1" % group,
        (top - span, top))}


def _busiest(rows: list, limit: Optional[int] = None) -> list:
    return sorted(rows, key=lambda r: -(r["down"] + r["up"]))[:limit]


def _device_rows(db) -> list:
    columns = ("mac", "name", "ip", "vendor", "kind", "link", "band", "online",
               "first_seen_ms", "last_seen_ms")
    return [dict(zip(columns, row), online=bool(row[7])) for row in db.execute(
        "SELECT %s FROM devices" % ", ".join(columns))]


def _flow_rows(db, where: str, args: list, limit: int) -> list:
    columns = ("flow_id", "ts_ms", "direction", "remote_host", "remote_ip", "remote_port",
               "protocol", "service", "country", "policy", "count")
    rows = db.execute(
        "SELECT %s, d.name, f.device_mac FROM flows f LEFT JOIN devices d "
        "ON d.mac = f.device_mac WHERE %s ORDER BY f.ts_ms DESC LIMIT ?"
        % (", ".join("f." + c for c in columns), where), args + [limit])
    return [dict(zip(columns + ("device", "device_mac"), row)) for row in rows]


def _not_in(routine) -> tuple:
    routine = sorted(routine)
    return "f.policy NOT IN (%s)" % ", ".join("?" for _ in routine), routine


def status(db) -> dict:
    return {"last_good": dict(db.execute("SELECT source, last_good_ms FROM sync_state")),
            "counts": store.counts(db)}


def overview(db, now_ms: int, routine=frozenset()) -> dict:
    zero = {"down": 0, "up": 0}
    day_all = _traffic(db, now_ms, DAY, "1")
    week_all = _traffic(db, now_ms, WEEK, "1")
    names = {d["mac"]: d for d in _device_rows(db)}
    by_device = _traffic(db, now_ms, DAY, "mac")
    top_devices = _busiest([
        dict(mac=mac, name=names.get(mac, {}).get("name", ""),
             kind=names.get(mac, {}).get("kind", ""), **sums)
        for mac, sums in by_device.items()], 8)
    top = _top(now_ms)
    top_apps = _busiest([
        {"app": row[0], "category": row[1], "down": row[2], "up": row[3]}
        for row in db.execute(
            "SELECT a.name, a.category, SUM(u.bytes_down), SUM(u.bytes_up) "
            "FROM app_usage u JOIN apps a USING (app_key) "
            "WHERE u.window_start_ms >= ? AND u.window_end_ms <= ? GROUP BY a.app_key",
            (top - DAY, top))], 8)
    blocked_day = db.execute(
        "SELECT COUNT(*) FROM flows WHERE action = 'blocked' AND ts_ms >= ?",
        (now_ms - DAY,)).fetchone()[0]
    not_routine, args = _not_in(routine)
    other = db.execute(
        "SELECT COUNT(*) FROM flows f WHERE action = 'blocked' AND ts_ms >= ? AND %s"
        % not_routine, [now_ms - DAY] + args).fetchone()[0]
    return {
        "timeline": _timeline(db, now_ms),
        "coverage": coverage(db, now_ms),
        "totals": {"day": day_all.get(1, zero), "week": week_all.get(1, zero)},
        "devices": {"known": len(names),
                    "online": sum(1 for d in names.values() if d["online"])},
        "top_devices": top_devices,
        "top_apps": top_apps,
        "blocked": {"routine": blocked_day - other, "other": other},
    }


def devices(db, now_ms: int) -> dict:
    zero = {"down": 0, "up": 0}
    day = _traffic(db, now_ms, DAY, "mac")
    week = _traffic(db, now_ms, WEEK, "mac")
    rows = [dict(d, day=day.get(d["mac"], zero), week=week.get(d["mac"], zero))
            for d in _device_rows(db)]
    rows.sort(key=lambda d: (-(d["week"]["down"] + d["week"]["up"]), d["name"]))
    return {"devices": rows, "coverage": coverage(db, now_ms)}


def device(db, mac: str, now_ms: int, routine=frozenset()) -> Optional[dict]:
    found = [d for d in _device_rows(db) if d["mac"] == mac]
    if not found:
        return None
    top = _top(now_ms)
    apps = _busiest([
        {"app": row[0], "category": row[1], "down": row[2], "up": row[3], "seconds": row[4]}
        for row in db.execute(
            "SELECT a.name, a.category, SUM(u.bytes_down), SUM(u.bytes_up), "
            "SUM(u.activity_seconds) FROM app_usage u JOIN apps a USING (app_key) "
            "WHERE u.mac = ? AND u.window_start_ms >= ? AND u.window_end_ms <= ? "
            "GROUP BY a.app_key", (mac, top - WEEK, top))])
    not_routine, args = _not_in(routine)
    since = now_ms - WEEK
    blocked_all = db.execute(
        "SELECT COUNT(*) FROM flows WHERE device_mac = ? AND action = 'blocked' "
        "AND ts_ms >= ?", (mac, since)).fetchone()[0]
    other = _flow_rows(
        db, "f.device_mac = ? AND f.action = 'blocked' AND f.ts_ms >= ? AND %s" % not_routine,
        [mac, since] + args, 50)
    other_count = db.execute(
        "SELECT COUNT(*) FROM flows f WHERE f.device_mac = ? AND f.action = 'blocked' "
        "AND f.ts_ms >= ? AND %s" % not_routine, [mac, since] + args).fetchone()[0]
    return {"device": found[0], "timeline": _timeline(db, now_ms, mac), "apps": apps,
            "coverage": coverage(db, now_ms),
            "blocked": {"routine": blocked_all - other_count, "other": other,
                        "other_total": other_count}}


def blocked(db, now_ms: int, routine=frozenset()) -> dict:
    since = now_ms - WEEK
    policies = [{"policy": row[0], "flows": row[1], "routine": row[0] in routine}
                for row in db.execute(
                    "SELECT policy, COUNT(*) FROM flows WHERE action = 'blocked' "
                    "AND ts_ms >= ? GROUP BY 1", (since,))]
    policies.sort(key=lambda p: (p["routine"], -p["flows"], p["policy"]))
    not_routine, args = _not_in(routine)
    other = _flow_rows(db, "f.action = 'blocked' AND f.ts_ms >= ? AND %s" % not_routine,
                       [since] + args, 200)
    return {"policies": policies, "other": other,
            "other_total": sum(p["flows"] for p in policies if not p["routine"])}


def _owners(db) -> dict:
    """The MAC addresses each IP address belongs to. A lease is newer than
    the traffic totals of a whole period, but may not name its device."""
    owners = {}
    for ip, mac in db.execute("SELECT DISTINCT ip, lower(mac) FROM device_traffic"):
        owners.setdefault(ip, set()).update({mac} - {""})
    for ip, mac in db.execute("SELECT ip, lower(mac) FROM dhcp_leases"):
        owners[ip] = {mac} if mac else owners.get(ip, set())
    return owners


def _device(owners, ip) -> str:
    """The MAC address behind an IP address, or the IP address itself if
    none is known or several devices have used it."""
    macs = owners.get(ip, ())
    return next(iter(macs)) if len(macs) == 1 else ip


def _labels(owners, labels) -> dict:
    """The names from config.json, with those given by IP address also
    under the MAC address. A name for the MAC address itself wins."""
    return dict({_device(owners, address): name for address, name in labels.items()}, **labels)


def _names(db, owners, labels) -> dict:
    """Device names by MAC address, or by IP address where no MAC address
    is known. Names from config.json go before the router's host names."""
    names = {}
    for ip, hostname in db.execute("SELECT ip, hostname FROM dhcp_leases"):
        device = _device(owners, ip)
        names[device] = hostname or names.get(device, "")
    return dict(names, **_labels(owners, labels))


def dhcp_leases(db, labels) -> dict:
    snapshot, owners = store.dhcp_lease_snapshot(db), _owners(db)
    labels = _labels(owners, labels)
    for lease in snapshot["leases"]:
        lease["hostname"] = (labels.get(_device(owners, lease["ip"])) or labels.get(lease["ip"])
                             or lease["hostname"])
    return snapshot


def device_traffic(db, labels={}):
    """Totals of the router's current counting period, busiest device
    first. Traffic without a known device is listed by its address."""
    names = _names(db, _owners(db), labels)
    found, period_start = {}, ""
    for mac, ip, service, up, down, period_start in db.execute(
            "SELECT mac, ip, service, bytes_up, bytes_down, period_start FROM device_traffic"):
        device = found.setdefault(mac or ip, {"mac": mac, "name": names.get(mac or ip, ""),
                                              "ips": set(), "down": 0, "up": 0, "types": {}})
        device["ips"].add(ip)
        kind = device["types"].setdefault(service, {"type": service, "down": 0, "up": 0})
        for total in (device, kind):
            total["down"] += down
            total["up"] += up

    def busiest(rows):
        return sorted(rows, key=lambda row: -(row["down"] + row["up"]))
    for device in found.values():
        device["ips"] = sorted(device["ips"], key=lambda ip: (":" in ip, ip))
        device["types"] = busiest(device["types"].values())
    return {"last_good_ms": store.last_good(db, "device_traffic"), "period_start": period_start,
            "devices": busiest(found.values())}


def destinations(db, labels={}, limit: int = 200) -> dict:
    """Recorded traffic to the internet per device, remote address and
    port, largest upload first, and the times it was recorded."""
    names, devices = _names(db, _owners(db), labels), {}
    for mac, remote_ip, protocol, port, up, down in db.execute(
        "SELECT device, remote_ip, protocol, port, SUM(bytes_up), SUM(bytes_down) "
        "FROM destinations GROUP BY device, remote_ip, protocol, port "
        "ORDER BY SUM(bytes_up) DESC, SUM(bytes_down) DESC"):
        device = devices.setdefault(mac, {"device": names.get(mac) or mac, "up": 0, "down": 0,
                                          "total": 0, "destinations": []})
        device["up"] += up
        device["down"] += down
        device["total"] += 1
        if device["total"] <= limit:
            device["destinations"].append({"remote_ip": remote_ip, "protocol": protocol,
                                           "port": port or None, "up": up, "down": down})
    return {"devices": sorted(devices.values(), key=lambda d: (-d["up"], -d["down"])),
            "recordings": [{"started_ms": start, "ended_ms": end} for start, end in db.execute(
                "SELECT started_ms, ended_ms FROM recordings ORDER BY started_ms DESC")]}


def connections(db, labels={}):
    """Connections from a device to the internet at the last read, added up
    per device, remote address and port. Most data first. Data is None
    where the router counted nothing."""
    owners = _owners(db)
    names = _names(db, owners, labels)
    homes = {ipaddress.ip_network("fc00::/7")}  # private IPv6, and the networks in use here
    for ip in owners:
        address = ipaddress.ip_interface(ip)
        if address.version == 6:
            # An address has the network of its first 64 bits, a leased prefix its own.
            homes.add(address.network if "/" in ip else ipaddress.ip_network((address.ip, 64), strict=False))

    def at_home(ip):
        address = ipaddress.ip_address(ip)
        return ip in owners or any(address in network for network in
                                   (PRIVATE_IPV4 if address.version == 4 else homes))

    def on_the_internet(ip):
        address = ipaddress.ip_address(ip)
        return not (at_home(ip) or address.is_multicast or address.is_link_local
                    or address.is_loopback or address.is_unspecified or address.is_reserved)

    found = {}
    for ip, remote_ip, protocol, port, size in db.execute(
            "SELECT ip, remote_ip, protocol, port, bytes_total FROM connections"):
        if not at_home(ip) or not on_the_internet(remote_ip):
            continue
        device = _device(owners, ip)
        group = found.setdefault(device, {
            "device": names.get(device) or device, "bytes": None, "connections": {}})
        row = group["connections"].setdefault((remote_ip, protocol, port), {
            "remote_ip": remote_ip, "protocol": protocol, "port": port, "bytes": None})
        if size is not None:
            for total in (group, row):
                total["bytes"] = (total["bytes"] or 0) + size

    def most_data(rows):
        return sorted(rows, key=lambda row: -(row["bytes"] or 0))
    for group in found.values():
        group["connections"] = most_data(group["connections"].values())
    return {"last_good_ms": store.last_good(db, "connections"), "devices": most_data(found.values())}
