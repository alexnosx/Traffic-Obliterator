"""Rules that raise flags, the since-last-look report, and a short
summary per device. Rules detect; they never act.

Days are local calendar days. Baseline rules stay quiet until a device
has 7 full days of history.
"""
from __future__ import annotations

import datetime
import statistics
from collections import Counter, defaultdict
from typing import Optional

from . import store

HOUR = 3600 * 1000
DAY = 24 * HOUR
WEEK = 7 * DAY
LEARNING_DAYS = 7
# An upload is a spike above 3 times the device's usual day, and only
# if it is also at least 100 MB above it.
UPLOAD_FACTOR = 3
UPLOAD_MARGIN = 100 * 1000 * 1000
# Downloading sends back about 2% as acknowledgements, so a day's upload
# counts only from 5% of its download.
UPLOAD_SHARE = 0.05
MIN_KNOWN_DAYS = 5          # of the 7 days that make "usual"
# An hour counts as using an app from 1 MB. Less is a page or an ad
# touching the app's servers, not use.
APP_USE_MIN = 1000 * 1000
SEVERITY_ORDER = "CASE severity WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END"


def day_of(ms: int) -> datetime.date:
    return datetime.date.fromtimestamp(ms / 1000)


def _midnight_ms(day: datetime.date) -> int:
    return int(datetime.datetime.combine(day, datetime.time()).timestamp() * 1000)


def _hours_in(day: datetime.date) -> int:
    """24, or 23 and 25 on the days the clocks change."""
    return (_midnight_ms(day + datetime.timedelta(1)) - _midnight_ms(day)) // HOUR


def _known_hours(db, since_ms: int, until_ms: int) -> set:
    """Hours read from the router, or holding rows."""
    return store.synced_hours(db, since_ms, until_ms) | {row[0] for row in db.execute(
        "SELECT DISTINCT window_start_ms FROM app_usage "
        "WHERE window_start_ms >= ? AND window_start_ms < ?", (since_ms, until_ms))}


def _label(day: datetime.date) -> str:
    return "%s %d %s" % (day.strftime("%a"), day.day, day.strftime("%b"))


def fmt_bytes(n: float) -> str:
    """The same format as the page."""
    if not n:
        return "0"
    units = ["B", "KB", "MB", "GB", "TB"]
    i = 0
    while n >= 1000 and i < len(units) - 1:
        n /= 1000
        i += 1
    text = "%.0f" % n if n >= 100 or i == 0 else ("%.1f" % n).replace(".0", "")
    return text + " " + units[i]


def _names(db) -> dict:
    return {mac: name or mac for mac, name in db.execute("SELECT mac, name FROM devices")}


def _first_use(db) -> dict:
    return dict(db.execute("SELECT mac, MIN(window_start_ms) FROM app_usage GROUP BY mac"))


# ---- rules ----

def _new_devices(db, now_ms, names):
    # Every device stored by the first sync is the starting point.
    first = db.execute("SELECT MIN(stored_ms) FROM devices").fetchone()[0]
    for mac, name, vendor, kind, stored in db.execute(
            "SELECT mac, name, vendor, kind, stored_ms FROM devices WHERE stored_ms > ?",
            (first,)):
        yield dict(rule="new_device", mac=mac, subject=mac, day=day_of(stored),
                   severity="medium", title="New device: %s" % (name or mac),
                   detail=", ".join(x for x in (vendor, kind) if x) or "Vendor and kind unknown",
                   event_ms=stored)


def _new_apps(db, now_ms, names):
    first_use = _first_use(db)
    for mac, key, app, category, start in db.execute(
            "SELECT u.mac, u.app_key, a.name, a.category, MIN(u.window_start_ms) "
            "FROM app_usage u JOIN apps a USING (app_key) "
            "WHERE u.bytes_up + u.bytes_down >= ? GROUP BY u.mac, u.app_key "
            "HAVING MIN(u.window_start_ms) >= ?", (APP_USE_MIN, now_ms - WEEK)):
        if start < first_use[mac] + LEARNING_DAYS * DAY:
            continue  # still learning what this device uses
        # One flag per device and app, whatever day its first use turns
        # out to be once missing hours are filled in.
        yield dict(rule="new_app", mac=mac, subject=key, day=None, severity="low",
                   title="%s used %s for the first time" % (names.get(mac, mac), app),
                   detail=category or "", event_ms=start)


def _upload_spikes(db, now_ms, names):
    first_day = {mac: day_of(ms) for mac, ms in _first_use(db).items()}
    since = now_ms - 15 * DAY
    # A baseline day counts only if every one of its hours was read: a
    # day with hours missing would look quieter than it was.
    hours_read = Counter(day_of(ms) for ms in _known_hours(db, since, now_ms))
    known = {day for day, hours in hours_read.items() if hours >= _hours_in(day)}
    daily = defaultdict(Counter)
    daily_down = defaultdict(Counter)
    for mac, start, up, down in db.execute(
            "SELECT mac, window_start_ms, SUM(bytes_up), SUM(bytes_down) FROM app_usage "
            "WHERE window_start_ms >= ? GROUP BY mac, window_start_ms", (since,)):
        daily[mac][day_of(start)] += up
        daily_down[mac][day_of(start)] += down
    today = day_of(now_ms)
    for mac, days in daily.items():
        for back in range(7):
            day = today - datetime.timedelta(back)
            # The first day is usually partial: 7 full days must follow it.
            if day < first_day[mac] + datetime.timedelta(LEARNING_DAYS + 1):
                continue
            before = [day - datetime.timedelta(n) for n in range(1, 8)]
            before = [d for d in before if d in known]
            if len(before) < MIN_KNOWN_DAYS:
                continue
            usual = statistics.median(days[d] for d in before)
            up = days[day]
            if (up > UPLOAD_FACTOR * usual and up - usual >= UPLOAD_MARGIN
                    and up >= UPLOAD_SHARE * daily_down[mac][day]):
                yield dict(rule="upload_spike", mac=mac, subject="upload", day=day,
                           severity="high",
                           title="%s uploaded %s on %s" % (names.get(mac, mac), fmt_bytes(up),
                                                           _label(day)),
                           detail="Usual is %s a day, the median of the days before" % fmt_bytes(usual),
                           event_ms=_midnight_ms(day))


def _owner_blocks(db, now_ms, names, routine):
    routine = sorted(routine)
    hits = defaultdict(lambda: [0, 0])
    # Whole local days, so a day's count never shrinks as the week slides.
    since = _midnight_ms(day_of(now_ms - WEEK))
    for mac, policy, ts, count in db.execute(
            "SELECT device_mac, policy, ts_ms, count FROM flows WHERE action = 'blocked' "
            "AND ts_ms >= ? AND policy != '' AND policy NOT IN (%s)"
            % ", ".join("?" for _ in routine), [since] + routine):
        hit = hits[(mac, policy, day_of(ts))]
        hit[0] += count
        hit[1] = max(hit[1], ts)
    for (mac, policy, day), (times, last) in hits.items():
        yield dict(rule="owner_block", mac=mac, subject=policy, day=day, severity="medium",
                   title="%s was blocked by your rule %s" % (names.get(mac, mac), policy),
                   detail="%d times on %s" % (times, _label(day)), event_ms=last)


def run(db, now_ms: int, routine=frozenset()) -> int:
    """Raise the flags the stored data supports. Returns how many are new."""
    names = _names(db)
    flags = [*_new_devices(db, now_ms, names), *_new_apps(db, now_ms, names),
             *_upload_spikes(db, now_ms, names), *_owner_blocks(db, now_ms, names, routine)]
    before = db.execute("SELECT COUNT(*) FROM flags").fetchone()[0]
    for flag in flags:
        store.upsert_flag(db, dict(flag, day=flag["day"].isoformat() if flag["day"] else ""),
                          now_ms)
    return db.execute("SELECT COUNT(*) FROM flags").fetchone()[0] - before


# ---- report ----

def _flags(db, where: str, args: list) -> list:
    columns = ("rule", "mac", "subject", "day", "severity", "title", "detail",
               "event_ms", "stored_ms")
    names = _names(db)
    rows = db.execute("SELECT %s, rowid FROM flags WHERE %s ORDER BY %s, event_ms DESC"
                      % (", ".join(columns), where, SEVERITY_ORDER), args)
    return [dict(zip(columns, row), device=names.get(row[1]), flag_id=row[-1]) for row in rows]


def mark_seen(db, receipt: int, shown_ms: int) -> None:
    store.mark_seen(db, receipt, shown_ms)


def report(db, now_ms: int) -> dict:
    """Flags stored since the last report the page finished showing.
    It goes by storage order, so a flag about an earlier event, or one
    stored with an older clock, is not missed. The receipt is what the
    page sends back once the report is on screen."""
    seen, since = store.last_seen(db)
    receipt = store.latest_flag(db)
    new = _flags(db, "rowid > ? AND rowid <= ?", [seen, receipt])
    return {"receipt": receipt, "since_ms": since, "new": new,
            "recent": _flags(db, "event_ms >= ?", [now_ms - WEEK]),
            "summaries": summaries(db, now_ms, new)}


def summaries(db, now_ms: int, new: list) -> list:
    """One sentence group per device: last 24 closed hours, plus news."""
    top = now_ms // HOUR * HOUR
    apps = defaultdict(list)
    for mac, app, down, up in db.execute(
            "SELECT u.mac, a.name, SUM(u.bytes_down), SUM(u.bytes_up) FROM app_usage u "
            "JOIN apps a USING (app_key) WHERE u.window_start_ms >= ? AND u.window_end_ms <= ? "
            "GROUP BY u.mac, u.app_key", (top - DAY, top)):
        apps[mac].append((down + up, app, down, up))
    news = Counter(flag["mac"] for flag in new)
    names = _names(db)
    hours_read = len(_known_hours(db, top - DAY, top))
    rows = []
    for mac in set(apps) | set(news):
        name = names.get(mac, mac)
        used = sorted(apps.get(mac, []), reverse=True)
        total = sum(u[0] for u in used)
        if used:
            if len(used) == 1:
                text = "%s used one application, %s." % (name, used[0][1])
            else:
                text = "%s used %d applications, mostly %s and %s." % (
                    name, len(used), used[0][1], used[1][1])
            text += " %s down, %s up." % (fmt_bytes(sum(u[2] for u in used)),
                                         fmt_bytes(sum(u[3] for u in used)))
        elif hours_read == 24:
            text = "%s had no traffic in the last 24 hours." % name
        elif hours_read:
            text = "%s had no traffic. Data covers %d of the last 24 hours." % (name, hours_read)
        else:
            text = "%s: no data for the last 24 hours." % name
        count = news.get(mac, 0)
        text += (" Nothing new." if not count else
                 " %d new flag%s since you last looked." % (count, "" if count == 1 else "s"))
        rows.append((total, name, {"mac": mac, "name": name, "text": text}))
    rows.sort(key=lambda r: (-r[0], r[1]))
    return [row[2] for row in rows]
