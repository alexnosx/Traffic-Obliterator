# Home Network Dashboard

A local dashboard for your home network. It runs on your own computer,
reads from your router, and keeps its data in a local database. Nothing
is sent anywhere else.

Status: connection test, collector, dashboard page, flags and report.

## Setup

1. Install Python 3.8 or newer. No extra packages are needed.
2. Open `config.json` and fill in your router details. If the file is
   missing, copy `config.example.json` to `config.json`.
3. Double-click `Test Router Connection.bat`.
4. Double-click `Open Dashboard.bat`. It reads the router, then opens
   the page in your browser. Close its window to stop it.

`config.json` holds your router key and `data/` holds your network
history. Both are listed in `.gitignore`. Do not share either one.

## Layout

    netdash/adapters/base.py    the contract every router adapter implements
    netdash/adapters/unifi.py   Ubiquiti UniFi adapter
    netdash/probe.py            read-only connection test
    netdash/collector.py        one sync run: python -m netdash.collector
    netdash/store.py            the local database, data/netdash.db
    netdash/survey.py           rules that raise flags, the report, summaries
    netdash/web/server.py       the local page, http://127.0.0.1:8377/
    netdash/web/queries.py      what the page shows, read from the database
    netdash/web/static/         the page itself
    netdash/config.py           config loading
    tests/                      python -m unittest discover -s tests -t .

## Supporting another router

The core only sees the normalized records in `adapters/base.py`
(Device, Flow, AppUsage). To add a router family:

1. Create `netdash/adapters/<family>.py` with a `RouterAdapter` subclass.
2. In its `__init__`, check its own settings from the `router` section of
   `config.json`, credentials included, and stop with a clear message
   when one is missing. The shared loader does not look inside.
3. Declare its `capabilities`. The collector reads only those sources.
4. Implement the `get_*` methods for those capabilities, and `probe()`
   as described in its docstring in `base.py`.
5. Add one line to `ADAPTERS` in `netdash/adapters/__init__.py`.
6. Add tests with a sanitized sample of the router's answers: no real
   addresses, names or credentials.

`tests/test_router_family.py` runs a devices-only family through the
config loader, connection test and sync.

The page does not hide sections yet. On a router without app usage or
blocked flows, the traffic and blocked sections would show "No data"
and zero. Adapt the page before using it with such a router.
