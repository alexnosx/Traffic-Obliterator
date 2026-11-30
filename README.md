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

A lease-only adapter gets the DHCP snapshot view. For other reduced
source sets, check the dashboard before sharing it as available features
can differ by family.
