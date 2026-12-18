# Traffic Obliterator

[![tests](https://github.com/alexnosx/Traffic-Obliterator/actions/workflows/tests.yml/badge.svg)](https://github.com/alexnosx/Traffic-Obliterator/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A local dashboard for your home network. It reads from your router, keeps
its history in a local database, and tells you in plain words what
changed since you last looked. It runs on your own computer, and nothing
is sent anywhere else.

![Overview: what changed since you last looked](docs/overview.png)

Screenshots show an invented household, not real data.

## What it shows

- **Devices:** everything the router knows, online or not.
- **Applications per device, per hour,** as the router recognises them,
  with download and upload.
- **Blocked traffic:** what the router's firewall stopped. The router's
  own built-in rules are counted as routine and kept out of the way.
- **Flags**, raised after every sync:
  - a new device on the network;
  - a device using an application for the first time, once the device
    has 7 days of history (from 1 MB in an hour, so a page or an ad
    touching an app's servers does not count);
  - a day's upload at least 3 times the device's usual, at least 100 MB
    above it, and at least 5% of that day's download;
  - a device blocked by a rule you created.
- **A report** of the flags since you last looked, and a one line
  summary per device for the last 24 hours.
- **Optional explanations** of a flag by a local AI model, through
  [Ollama](https://ollama.com). The case never leaves your computer.

![Report: flags and a summary per device](docs/report.png)

## What it needs

- A Ubiquiti UniFi console running the UniFi Network application, and an
  API key for it. Tested on a UniFi Dream Router 7 with Network 11.0.99.
  Other UniFi consoles probably work but have not been tried.
- Python 3.11 or newer (tested on 3.11 and 3.13). No other packages.
- Optional: Ollama with a local model, for the explanations.

## Setup

1. Create an API key in the UniFi Network application, under
   Integrations. The dashboard only reads; a key for a view-only account
   should be enough, but that has not been tested yet.
2. Copy `config.example.json` to `config.json`. Set `host` to your
   router's address and paste the key into `api_key`.
3. Test the connection, then open the dashboard:
   - **Windows:** double-click `Test Router Connection.bat`, then
     `Open Dashboard.bat`.
   - **macOS and Linux:** from this folder, run
     `python3 -m netdash.probe`, then `python3 -m netdash.web.server`.

The dashboard syncs with the router, then opens at
`http://127.0.0.1:8377/` in your browser. Close its window, or stop the
command, to stop it.

`config.json` holds your router key and `data/` holds your network
history. Both are listed in `.gitignore`. Do not share either one.

## OpenWrt pilot on the ASUS TUF-AX6000

Use the `codex/openwrt-qualification` branch with Python 3.8 or newer.
The pilot was tested offline against OpenWrt response shapes. Its first
live check is on the ASUS running OpenWrt 23.05.5.

1. Connect the PC to the ASUS LAN. The router needs an existing HTTPS
   management interface with authenticated `ubus` available at `/ubus`.
   Use an account allowed to read `luci-rpc.getDHCPLeases`. The probe also
   attempts optional firmware and WAN reads.
2. Copy `config.openwrt.example.json` to `config.json` in a separate checkout
   for this household. Set the HTTPS origin and your RPC username. Use the
   name on the router certificate. If it uses a local certificate authority,
   add `"ca_file"` under `router` with the path to its trusted PEM file.
3. Run **Test Router Connection.bat** and enter the router password at the
   prompt. Look for **available** next to **DHCP lease snapshot**. The report
   gives counts and read errors. It does not include the lease rows.
4. Run **Open Dashboard.bat**, enter your password, and compare the DHCP
   leases displayed with LuCI. Use **Sync now** to read another snapshot.
   A failed read leaves the most recent successful snapshot on screen.

The app stores the leases locally in `data/netdash-openwrt.db`. Leases are
address assignments and can persist after disconnect. WAN bytes are probe
diagnostics. Application usage, blocked flows and rule flags require
other data sources.

## Layout

    netdash/adapters/base.py    the contract every router adapter implements
    netdash/adapters/unifi.py   Ubiquiti UniFi adapter
    netdash/probe.py            read-only connection test
    netdash/collector.py        one sync run: python -m netdash.collector
    netdash/store.py            the local database, data/netdash.db
    netdash/survey.py           rules that raise flags, the report, summaries
    netdash/analysis.py         evidence for one flag and local model analysis
    netdash/web/server.py       the local page, http://127.0.0.1:8377/
    netdash/web/queries.py      what the page shows, read from the database
    netdash/web/static/         the page itself
    netdash/config.py           config loading
    tests/                      python -m unittest discover -s tests -t .

## Supporting another router

The core only sees the normalized records in `netdash/adapters/base.py`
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

A lease-only adapter gets the DHCP snapshot view. For other reduced
source sets, check the dashboard before sharing it as available features
can differ by family.
