"""The daily report: one run, started by Windows (see windows.py).

Between 11:00 and 12:00, on the home network, it syncs, picks out
yesterday, writes data/report.html and shows a notification if there is
something to mention. At any other time, and on any other network, it
does nothing.

Run: python -m netdash.daily
"""
from __future__ import annotations

import datetime
import html
import json
import os
import urllib.request
from urllib.parse import urlsplit

from . import analysis, collector, store, survey, windows
from .adapters import load_adapter
from .config import DATA_DIR, load_config
from .web.server import PORT, is_running as dashboard_is_running

START_HOUR, END_HOUR = 11, 12
TITLE = "Home network, yesterday"

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Home network report</title>
<style>
:root { color-scheme: light; --plane: #f9f9f7; --surface: #fcfcfb; --ink: #0b0b0b; --ink-2: #52514e;
  --grid: #e1e0d9; --border: rgba(11,11,11,.12); --low: #6f6d68; --medium: #ec835a; --high: #c43232; }
@media (prefers-color-scheme: dark) { :root { color-scheme: dark; --plane: #0d0d0d; --surface: #1a1a19;
  --ink: #f0efec; --ink-2: #c3c2b7; --grid: #2c2c2a; --border: rgba(255,255,255,.14); --low: #9b9992;
  --medium: #e8895f; --high: #ef6b6b; } }
* { box-sizing: border-box; }
body { margin: 0; background: var(--plane); color: var(--ink); font: 15px/1.5 system-ui, "Segoe UI", sans-serif; }
main { max-width: 760px; margin: 0 auto; padding: 32px 24px; overflow-wrap: anywhere; }
h1 { margin: 0 0 2px; font-size: 22px; }
p { margin: 0; color: var(--ink-2); }
ul { list-style: none; margin: 16px 0 14px; padding: 5px 20px; background: var(--surface);
  border: 1px solid var(--border); border-radius: 10px; }
li { display: grid; grid-template-columns: 84px minmax(0, 1fr); gap: 12px; padding: 11px 0;
  border-bottom: 1px solid var(--grid); }
li:last-child { border-bottom: 0; }
b { font-weight: 600; }
small { display: block; margin-top: 2px; font-size: 13.5px; color: var(--ink-2); }
.severity { font-size: 13px; color: var(--ink-2); }
.severity::before { content: ""; display: inline-block; width: 8px; height: 8px; margin-right: 6px;
  border-radius: 50%%; background: var(--low); }
.medium::before { background: var(--medium); }
.high::before { background: var(--high); }
</style>
</head>
<body><main>
%s
</main></body>
</html>
"""


# ---- what happened on one day ----

def _clock(ms: int) -> str:
    return datetime.datetime.fromtimestamp(ms / 1000).strftime("%H:%M")


def _things(db, day: datetime.date) -> list:
    """The flags about this day, most severe first."""
    start = survey._midnight_ms(day)
    end = survey._midnight_ms(day + datetime.timedelta(1))
    joined = dict(db.execute("SELECT mac, first_seen_ms FROM devices"))
    things = []
    for flag_id, rule, mac, flag_day, severity, title, detail, event in db.execute(
            "SELECT rowid, rule, mac, day, severity, title, detail, event_ms FROM flags "
            "ORDER BY %s, event_ms" % survey.SEVERITY_ORDER).fetchall():
        if rule == "new_device":
            # The flag carries the time of the sync that found the
            # device. The router knows when it really joined.
            event = joined.get(mac) or event
        if not (flag_day == day.isoformat() if rule in ("upload_spike", "owner_block")
                else start <= event < end):
            continue
        on_day = " on " + survey._label(day)
        parts = [detail.removesuffix(on_day)] if detail else []
        if rule == "new_device":
            parts.append("Joined at %s" % _clock(event))
        elif rule == "new_app":
            parts.append("At %s" % _clock(event))
        elif rule == "upload_spike":
            used = analysis.build_case(db, flag_id)["app_usage"]
            # A sync during the day can raise this before the day's
            # downloads are in. The whole day decides.
            if used["bytes_up"] < survey.UPLOAD_SHARE * used["bytes_down"]:
                continue
            top = used["top_upload_apps"]
            if top:
                parts.append("Mostly %s, %s" % (top[0]["application"],
                                                survey.fmt_bytes(top[0]["bytes_up"])))
        things.append(dict(rule=rule, severity=severity, title=title.removesuffix(on_day),
                           detail=" ".join(part + "." for part in parts)))
    return things


def _totals(db, day: datetime.date) -> str:
    start = survey._midnight_ms(day)
    end = survey._midnight_ms(day + datetime.timedelta(1))
    read, hours = len(survey._known_hours(db, start, end)), survey._hours_in(day)
    if read < hours:
        raise RuntimeError("Only %d of %d hours could be read." % (read, hours))
    down, up, devices = db.execute(
        "SELECT COALESCE(SUM(bytes_down), 0), COALESCE(SUM(bytes_up), 0), COUNT(DISTINCT mac) "
        "FROM app_usage WHERE window_start_ms >= ? AND window_end_ms <= ?", (start, end)).fetchone()
    return "Whole network: %s down, %s up, %d device%s. All %d hours were read." % (
        survey.fmt_bytes(down), survey.fmt_bytes(up), devices, "" if devices == 1 else "s", hours)


def _count(things: list) -> str:
    return "%d thing%s to mention" % (len(things), "" if len(things) == 1 else "s")


def _heading(day: datetime.date) -> str:
    return "<h1>%s %d %s</h1>" % (day.strftime("%A"), day.day, day.strftime("%B"))


def _report_page(day, things, totals) -> str:
    # Names come from the network, so everything is escaped.
    rows = "".join(
        '<li><span class="severity %s">%s</span><div><b>%s</b><small>%s</small></div></li>\n' % (
            thing["severity"], thing["severity"].capitalize(),
            html.escape(thing["title"]), html.escape(thing["detail"])) for thing in things)
    return PAGE % "\n".join([
        _heading(day), "<p>%s</p>" % (_count(things) if things else "Nothing to mention"),
        "<ul>\n%s</ul>" % rows if things else "<br>", "<p>%s</p>" % html.escape(totals)])


def _failure_page(day, error: str) -> str:
    return PAGE % "\n".join([
        _heading(day), "<p>Yesterday could not be read. The program tries again until noon.</p>",
        "<ul><li><span>Reason</span><div>%s</div></li></ul>" % html.escape(error)])


# ---- one run ----

def _sync_in_dashboard() -> dict:
    """An open dashboard owns the database, so it does the sync."""
    request = urllib.request.Request("http://127.0.0.1:%d/api/sync" % PORT, data=b"{}",
                                     headers={"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=600) as reply:
        return json.load(reply)["report"]


def _sync(db, router: dict, now_ms: int) -> None:
    if dashboard_is_running():
        report = _sync_in_dashboard()
    else:
        adapter = load_adapter(router)
        adapter.ensure_trusted()  # cannot ask here: an unknown router stops the run
        report = collector.sync(adapter, db, now_ms)
    failed = ["%s: %s" % (source, result["error"])
              for source, result in report.items() if not result["ok"]]
    if failed:
        raise RuntimeError("\n".join(failed))


def run(now: datetime.datetime) -> None:
    state_path, page = DATA_DIR / "daily.json", DATA_DIR / "report.html"
    if not START_HOUR <= now.hour < END_HOUR or not state_path.exists():
        return
    state = json.loads(state_path.read_text(encoding="utf-8"))
    today, yesterday = now.date(), now.date() - datetime.timedelta(1)
    if state.get("done") == today.isoformat():
        return

    def remember(**changes):
        state.update(changes)
        # Written aside first: a cut-short write cannot damage the state.
        aside = state_path.with_suffix(".tmp")
        aside.write_text(json.dumps(state), encoding="utf-8")
        os.replace(aside, state_path)

    try:
        router = load_config()["router"]
        # Nothing is sent to a router that is not the one at home.
        if windows.hardware_address(router_host(router)) != state["home"]:
            return
        db = store.open_db(DATA_DIR / "netdash.db")
        try:
            _sync(db, router, int(now.timestamp() * 1000))
            things, totals = _things(db, yesterday), _totals(db, yesterday)
        finally:
            db.close()
    except (Exception, SystemExit) as exc:  # the config checks stop with SystemExit
        page.write_text(_failure_page(yesterday, str(exc)), encoding="utf-8")
        if state.get("failure_told") != today.isoformat():
            windows.notify(TITLE, "Yesterday could not be read. Click for details.", page)
            remember(failure_told=today.isoformat())
        return
    page.write_text(_report_page(yesterday, things, totals), encoding="utf-8")
    # Blocks by the owner's own rules are not news by themselves.
    if any(thing["rule"] != "owner_block" for thing in things):
        windows.notify(TITLE, _count(things) + ". Click to read.", page)
    remember(done=today.isoformat())


def router_host(router: dict) -> str:
    host = str(router.get("host", "")).strip()
    return urlsplit(host if "//" in host else "//" + host).hostname or ""


if __name__ == "__main__":
    run(datetime.datetime.now())
