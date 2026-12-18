"""SQLite store. Every table is keyed, so storing a row again replaces
its values and never adds a second row. stored_ms is when a row was
first stored and is never changed afterwards."""
from __future__ import annotations

import sqlite3
from typing import Iterable, Optional

from .adapters.base import AppUsage, Device, Flow

DESTINATION_DAYS = 30
SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    mac TEXT PRIMARY KEY, name TEXT, ip TEXT, vendor TEXT, kind TEXT,
    link TEXT, band TEXT, signal_dbm INTEGER, online INTEGER,
    first_seen_ms INTEGER, last_seen_ms INTEGER, stored_ms INTEGER);
CREATE TABLE IF NOT EXISTS apps (
    app_key TEXT PRIMARY KEY, name TEXT, category TEXT);
CREATE TABLE IF NOT EXISTS app_usage (
    mac TEXT, app_key TEXT, window_start_ms INTEGER, window_end_ms INTEGER,
    bytes_up INTEGER, bytes_down INTEGER, activity_seconds INTEGER,
    stored_ms INTEGER,
    PRIMARY KEY (mac, app_key, window_start_ms, window_end_ms));
CREATE TABLE IF NOT EXISTS flows (
    flow_id TEXT PRIMARY KEY, ts_ms INTEGER, device_mac TEXT,
    remote_host TEXT, remote_ip TEXT, remote_port INTEGER, protocol TEXT,
    service TEXT, country TEXT, bytes_up INTEGER, bytes_down INTEGER,
    direction TEXT, action TEXT, policy TEXT, count INTEGER,
    stored_ms INTEGER);
CREATE TABLE IF NOT EXISTS sync_state (
    source TEXT PRIMARY KEY, last_good_ms INTEGER);
CREATE TABLE IF NOT EXISTS dhcp_leases (
    ip TEXT, hostname TEXT, mac TEXT);
CREATE TABLE IF NOT EXISTS device_traffic (
    mac TEXT, ip TEXT, service TEXT, bytes_up INTEGER, bytes_down INTEGER,
    period_start TEXT);
CREATE TABLE IF NOT EXISTS connections (
    ip TEXT, remote_ip TEXT, protocol TEXT, port INTEGER, bytes_total INTEGER);
CREATE TABLE IF NOT EXISTS destinations (
    hour_ms INTEGER, device TEXT, remote_ip TEXT, protocol TEXT, port INTEGER,
    bytes_up INTEGER, bytes_down INTEGER,
    PRIMARY KEY (hour_ms, device, remote_ip, protocol, port));
CREATE TABLE IF NOT EXISTS recordings (
    started_ms INTEGER PRIMARY KEY, ended_ms INTEGER);
CREATE TABLE IF NOT EXISTS synced_hours (
    hour_ms INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS flags (
    rule TEXT, mac TEXT, subject TEXT, day TEXT, severity TEXT, title TEXT,
    detail TEXT, event_ms INTEGER, stored_ms INTEGER,
    PRIMARY KEY (rule, mac, subject, day));
CREATE TABLE IF NOT EXISTS seen (
    flag_seq INTEGER PRIMARY KEY, shown_ms INTEGER);
CREATE TABLE IF NOT EXISTS analyses (
    flag_seq INTEGER, model TEXT, prompt_version TEXT, evidence TEXT, answer TEXT,
    PRIMARY KEY (flag_seq, model, prompt_version));
"""


def open_db(path) -> sqlite3.Connection:
    # The web server uses the connection from its serving thread, one
    # request at a time.
    db = sqlite3.connect(str(path), check_same_thread=False)
    db.execute("PRAGMA secure_delete = ON")  # deleted history leaves the file too
    db.executescript(SCHEMA)
    return db


def _upsert(db, table: str, key: Iterable[str], row: dict) -> None:
    """Insert, or replace every value except the key and stored_ms."""
    key = tuple(key)
    replaced = [c for c in row if c not in key and c != "stored_ms"]
    db.execute(
        "INSERT INTO %s (%s) VALUES (%s) ON CONFLICT (%s) DO UPDATE SET %s" % (
            table, ", ".join(row), ", ".join("?" for _ in row), ", ".join(key),
            ", ".join("%s = excluded.%s" % (c, c) for c in replaced)),
        list(row.values()))


def upsert_devices(db, devices: Iterable[Device], now_ms: int) -> None:
    for d in devices:
        _upsert(db, "devices", ["mac"], dict(
            mac=d.mac, name=d.name, ip=d.ip, vendor=d.vendor, kind=d.kind,
            link=d.link, band=d.band, signal_dbm=d.signal_dbm,
            online=int(d.online), first_seen_ms=d.first_seen_ms,
            last_seen_ms=d.last_seen_ms, stored_ms=now_ms))


def replace_dhcp_leases(db, leases):
    """Replace the snapshot within the collector's source transaction."""
    db.execute("DELETE FROM dhcp_leases")
    db.executemany("INSERT INTO dhcp_leases (ip, hostname, mac) VALUES (?, ?, ?)",
                   ((lease.ip, lease.hostname, lease.mac) for lease in leases))


def dhcp_lease_snapshot(db):
    return {"last_good_ms": last_good(db, "dhcp_leases"),
            "leases": [dict(ip=ip, hostname=name, mac=mac) for ip, name, mac in db.execute(
                "SELECT ip, hostname, mac FROM dhcp_leases "
                "ORDER BY instr(ip, ':'), hostname COLLATE NOCASE, ip, mac")]}


def replace_device_traffic(db, rows):
    """Running totals: a new read replaces the last one, never adds to it."""
    db.execute("DELETE FROM device_traffic")
    db.executemany("INSERT INTO device_traffic VALUES (?, ?, ?, ?, ?, ?)",
                   ((t.device_mac, t.ip, t.service, t.bytes_up, t.bytes_down, t.period_start)
                    for t in rows))


def replace_connections(db, rows):
    """A snapshot: a new read replaces the last one, so no history is kept."""
    db.execute("DELETE FROM connections")
    db.executemany("INSERT INTO connections VALUES (?, ?, ?, ?, ?)",
                   ((c.ip, c.remote_ip, c.protocol, c.port, c.bytes_total) for c in rows))


def add_destinations(db, totals: dict, periods: dict) -> None:
    """Add recorded traffic to the hourly totals. The port is 0 if there is none."""
    db.executemany(
        "INSERT INTO destinations VALUES (?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (hour_ms, device, remote_ip, protocol, port) DO UPDATE SET "
        "bytes_up = bytes_up + excluded.bytes_up, bytes_down = bytes_down + excluded.bytes_down",
        [key + tuple(sizes) for key, sizes in totals.items()])
    db.executemany("INSERT INTO recordings VALUES (?, ?) ON CONFLICT (started_ms) "
                   "DO UPDATE SET ended_ms = excluded.ended_ms", list(periods.items()))


def delete_old_destinations(db, now_ms: int) -> None:
    oldest = now_ms - DESTINATION_DAYS * 24 * 3600 * 1000
    db.execute("DELETE FROM destinations WHERE hour_ms < ?", (oldest,))
    db.execute("DELETE FROM recordings WHERE ended_ms < ?", (oldest,))


def delete_destinations(db) -> None:
    db.execute("DELETE FROM destinations")
    db.execute("DELETE FROM recordings")


def upsert_app_usage(db, rows: Iterable[AppUsage], now_ms: int) -> None:
    for u in rows:
        _upsert(db, "apps", ["app_key"], dict(
            app_key=u.app_key, name=u.app, category=u.category))
        _upsert(db, "app_usage",
                ["mac", "app_key", "window_start_ms", "window_end_ms"], dict(
                    mac=u.device_mac, app_key=u.app_key,
                    window_start_ms=u.start_ms, window_end_ms=u.end_ms,
                    bytes_up=u.bytes_up, bytes_down=u.bytes_down,
                    activity_seconds=u.activity_seconds, stored_ms=now_ms))


def upsert_flows(db, flows: Iterable[Flow], now_ms: int) -> None:
    for f in flows:
        _upsert(db, "flows", ["flow_id"], dict(
            flow_id=f.flow_id, ts_ms=f.ts_ms, device_mac=f.device_mac,
            remote_host=f.dest_host, remote_ip=f.dest_ip,
            remote_port=f.dest_port, protocol=f.protocol, service=f.service,
            country=f.country, bytes_up=f.bytes_up, bytes_down=f.bytes_down,
            direction=f.direction, action=f.action, policy=f.policy,
            count=f.count, stored_ms=now_ms))


def last_good(db, source: str) -> Optional[int]:
    row = db.execute("SELECT last_good_ms FROM sync_state WHERE source = ?",
                     (source,)).fetchone()
    return row[0] if row else None


def set_last_good(db, source: str, now_ms: int) -> None:
    _upsert(db, "sync_state", ["source"],
            dict(source=source, last_good_ms=now_ms))


def mark_hour_synced(db, hour_ms: int) -> None:
    """An hour of app usage was read from the router. An hour that was
    read and has no rows is a quiet hour; one never read is unknown."""
    db.execute("INSERT OR IGNORE INTO synced_hours (hour_ms) VALUES (?)", (hour_ms,))


def synced_hours(db, since_ms: int, until_ms: int) -> set:
    return {row[0] for row in db.execute(
        "SELECT hour_ms FROM synced_hours WHERE hour_ms >= ? AND hour_ms < ?",
        (since_ms, until_ms))}


def upsert_flag(db, flag: dict, now_ms: int) -> None:
    """A flag is unique per rule, device, subject and day. Raising it
    again updates its text and keeps when it was first stored."""
    _upsert(db, "flags", ["rule", "mac", "subject", "day"], dict(flag, stored_ms=now_ms))


# A flag's rowid is its storage order. It only grows (flags are never
# deleted), whatever the clock says or which process stored the flag,
# so "seen up to flag N" cannot skip a flag.

def latest_flag(db) -> int:
    return db.execute("SELECT COALESCE(MAX(rowid), 0) FROM flags").fetchone()[0]


def mark_seen(db, flag_seq: int, shown_ms: int) -> None:
    """Showing the same flags again moves the time they were last shown."""
    _upsert(db, "seen", ["flag_seq"], dict(flag_seq=flag_seq, shown_ms=shown_ms))


def last_seen(db) -> tuple:
    """(last flag seen, when) or (0, None) before the first report."""
    row = db.execute("SELECT flag_seq, shown_ms FROM seen "
                     "ORDER BY flag_seq DESC LIMIT 1").fetchone()
    return tuple(row) if row else (0, None)


def saved_analysis(db, key: tuple, evidence: str) -> Optional[str]:
    row = db.execute("SELECT answer FROM analyses WHERE flag_seq = ? AND model = ? "
                     "AND prompt_version = ? AND evidence = ?", (*key, evidence)).fetchone()
    return row[0] if row else None


def save_analysis(db, key: tuple, evidence: str, answer: str) -> None:
    flag_seq, model, prompt_version = key
    _upsert(db, "analyses", ["flag_seq", "model", "prompt_version"],
            dict(flag_seq=flag_seq, model=model, prompt_version=prompt_version,
                 evidence=evidence, answer=answer))


def counts(db) -> dict:
    return {table: db.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]
            for table in ("devices", "apps", "app_usage", "flows")}
