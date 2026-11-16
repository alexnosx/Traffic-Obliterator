# Home Network Dashboard

A local dashboard for your home network. It runs on your own computer,
reads from your router, and keeps its data in a local database. Nothing
is sent anywhere else.

Status: connection test and collector. The dashboard page comes next.

## Setup

1. Install Python 3.8 or newer. No extra packages are needed.
2. Open `config.json` and fill in your router details. If the file is
   missing, copy `config.example.json` to `config.json`.
3. Double-click `Test Router Connection.bat`.

`config.json` holds your router key and `data/` holds your network
history. Both are listed in `.gitignore`. Do not share either one.

## Layout

    netdash/adapters/base.py    the contract every router adapter implements
    netdash/adapters/unifi.py   Ubiquiti UniFi adapter
    netdash/probe.py            read-only connection test
    netdash/collector.py        one sync run: python -m netdash.collector
    netdash/store.py            the local database, data/netdash.db
    netdash/config.py           config loading
    tests/                      python -m unittest discover -s tests -t .

## Supporting another router

The core only sees the normalized records in `adapters/base.py`
(Device, Flow, AppUsage). To add a router brand:

1. Create `netdash/adapters/<brand>.py` with a `RouterAdapter` subclass.
2. Implement `probe()` and whichever `get_*` methods the router can feed.
3. Declare its `capabilities`. Sections the router cannot feed are hidden.
4. Add one line to `ADAPTERS` in `netdash/adapters/__init__.py`.
