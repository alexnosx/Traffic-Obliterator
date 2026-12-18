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

## Limits

- **One router only: the gateway.** Set `host` to the router that connects
  your home to the internet, because that is where the relevant traffic
  passes. Reading from more routers, access points or repeaters on the
  same network is not supported.
- **No destinations on UniFi.** The UniFi Dream Router logs blocked
  connections only, so the dashboard cannot say which sites a device
  visited. On OpenWrt they can be
  [recorded](#recording-destinations-with-softflowd), as addresses without
  site names.
- **It only collects while it is open.** Nothing runs in the background.
  The router keeps hourly application data for about 7 days and blocked
  traffic for about 2 weeks, so open it at least weekly to avoid gaps.
- **The router API it uses is undocumented.** A UniFi update can change
  it without notice.
- **This computer only.** The page answers only on this computer, and
  there is no login. While you record destinations on OpenWrt, the app also
  receives data from the router's address on UDP port 2055. It never
  answers.

## Privacy and security

- Every request to the router is a read, and nothing changes router
  settings. The one exception is on OpenWrt: the recording button starts
  and stops `softflowd`, if you installed it.
- The key is only ever sent to the configured router address, over
  https, and never through a redirect. The router's own certificate is
  not checked by default, because UniFi consoles ship with a self-signed
  one.
- The page loads nothing from the internet and runs no outside scripts.
- On OpenWrt, the question mark next to a remote address opens
  [ipinfo.io](https://ipinfo.io) in a new browser tab. That site then sees
  the address you looked up and your own public address. Nothing is sent
  until you click.

Details are in [ARCHITECTURE.md](ARCHITECTURE.md).

## About this project

I built this for my own home network, and it changes when my needs
change. Fork it and make it yours. No support is promised.

It was built by one person directing AI agents. Claude and Codex wrote
the code and reviewed each other's work, review findings were taken or
declined against one stated rule, and the reasons are recorded. The
story, the reviews and the decisions are in
[How this was built](docs/how-it-was-built/README.md), with the plan in
[PLAN.md](PLAN.md). The rules the agents work by are in
[AGENTS.md](AGENTS.md).

## Flag analysis

Install Ollama and download a local model that supports structured output.
Disable Ollama's cloud features with `OLLAMA_NO_CLOUD=1` and restart Ollama.
Set `analysis.model` in `config.json` to the exact installed model tag, then
restart the dashboard. An empty or omitted model keeps analysis disabled.
See the [Ollama local FAQ](https://docs.ollama.com/faq).

Click **Analyze** on a flag in Overview or Report. The dashboard sends
one case to Ollama at `127.0.0.1:11434` and stores the validated answer in
its local database. Expand **Case evidence** to check the citations.
Clicking **Analyze** again after a reload reuses the saved answer while
the evidence, model tag and prompt version match.

## OpenWrt pilot on the ASUS TUF-AX6000

Use the `codex/openwrt-qualification` branch with Python 3.8 or newer.
It has read leases and traffic from one ASUS running OpenWrt 23.05.5.
Other units have not been tried. Unlike UniFi, the router's certificate is
always checked.

1. Connect the PC to the ASUS LAN. The router needs an existing HTTPS
   management interface with authenticated `ubus` available at `/ubus`.
   Use an account allowed to read `luci-rpc.getDHCPLeases`. Traffic per
   device also needs `nlbwmon` with its LuCI page, and an account that can
   open that page. The probe also attempts optional firmware and WAN reads.
2. Copy `config.openwrt.example.json` to `config.json`. Set `host` to the
   router's HTTPS origin. Use the name on the router certificate. If it uses
   a local certificate authority, add `"ca_file"` under `router` with the path to its trusted PEM file.
   For OpenWrt's default self-signed certificate, add `"cert_sha256"` instead,
   with the certificate's SHA-256 fingerprint. Use the **certificate**
   fingerprint your browser shows, not the **public key** one. The host can
   then be an IP address. The app refuses any other certificate before it
   sends the password. Update the setting if the router gets a new certificate.
3. Run **Test Router Connection.bat** and enter the router username and
   password at the prompt. Once the router accepts them, the app offers to
   save them (see below). Look for **available** next to **DHCP lease
   snapshot** and **Traffic per device**. The report gives counts and read
   errors. It does not include the lease rows.
4. Run **Open Dashboard.bat**, enter your login if asked, and compare the DHCP
   leases displayed with LuCI, and the traffic totals with LuCI's Bandwidth
   Monitor page. Both use the same units, with 1024 bytes to a KiB. Use
   **Sync now** to read another snapshot. A failed read leaves the most
   recent successful snapshot on screen.

If you accept, the username and password are saved in the file that
`"env_file"` in `config.json` names. Without that setting it is
`~/.traffic-obliterator/env`, where `~` is your user folder (`%USERPROFILE%`
on Windows). Later starts read the login from there and ask only for what is
missing or rejected by the router. To change the login or stop saving it,
delete the file. Keep it outside this project, so it cannot be committed.

- **Windows** encrypts the login for your Windows account (DPAPI). A copy of
  the file is of no use to another user or on another computer. A login
  saved as plain text is encrypted at the next start.
- **macOS and Linux** keep it as plain text that only your user can read.

Any program you run can still read the login, also on Windows, so prefer a
router account with few rights over `root`. `.claude/settings.json` tells
Claude Code's file tools not to open the default folder, but that does not
stop a script or cover another path.

The dashboard has four tabs: **Traffic per device**, **Current
connections**, **Destinations** and **DHCP leases**.

To give devices your own names, add `"names"` to `config.json`, next to
`"router"`, and restart the dashboard. The names are shown in every tab.

```json
"names": {
  "02:00:00:00:00:01": "Desktop",
  "192.168.1.20": "Printer"
}
```

Use the MAC address where you can, because an IP address can move to another
device.

The app stores the leases locally in `data/netdash-openwrt.db`. Leases are
address assignments and can persist after disconnect. WAN bytes are probe
diagnostics. Traffic per device is the router's running total for its
current counting period, split by port-based type such as HTTPS or DNS. A
new read replaces the last one.

**Current connections** lists what each device had open to the internet at
the last sync: the remote address, the port, and the data so far in both
directions together. A new read replaces the last one, so connections that
open and close between syncs are never shown and no history is kept.
Connections started from the internet are not listed.

**Destinations** lists, for each device, the internet addresses it exchanged
data with while you were recording, with upload and download apart. It is
the only tab that keeps a history: hourly totals, deleted after 30 days, or
sooner with **Delete all recorded destinations**.

Application usage, blocked flows and rule flags require other data sources.

### Recording destinations with softflowd

The **Destinations** tab shows which internet addresses each device sends
data to. It needs the `softflowd` exporter on the router, which sends
NetFlow (IPFIX) records to this computer. You install and configure it
yourself. After that, the app starts it when you press **Start recording**
and stops it when you press **Stop recording**. It changes nothing else on
the router. These steps are for OpenWrt 23.05.

In the commands below, replace `ROUTER_ADDRESS` with the router's LAN
address and `PC_ADDRESS` with this computer's. Reserve the computer's
address in LuCI first, so that it does not change.

1. Connect to the router with `ssh root@ROUTER_ADDRESS` and install the
   exporter:

   ```sh
   opkg update
   opkg install softflowd
   ```

2. Configure it in the same session:

   ```sh
   uci set softflowd.@softflowd[0].enabled='1'
   uci set softflowd.@softflowd[0].interface='br-lan'
   uci set softflowd.@softflowd[0].host_port='PC_ADDRESS:2055'
   uci set softflowd.@softflowd[0].export_version='10'
   uci set softflowd.@softflowd[0].sampling_rate='1'
   uci set softflowd.@softflowd[0].tracking_level='ether'
   uci set softflowd.@softflowd[0].timeout='maxlife=60'
   uci set softflowd.@softflowd[0].filter='not udp port 2055'
   uci commit softflowd
   /etc/init.d/softflowd disable
   /etc/init.d/softflowd stop
   ```

   `enabled` only allows it to run. The last two commands stop it and keep
   it from starting with the router. `sampling_rate` 1 counts every packet,
   where the default counts 1 in 100. `ether` adds the MAC addresses the app
   needs to recognize devices. `maxlife=60` reports long connections about
   every minute.

3. On Windows, open PowerShell **as administrator** and let the router's
   records through the firewall, on private networks only:

   ```powershell
   New-NetFirewallRule -DisplayName "Traffic Obliterator NetFlow" -Direction Inbound -Protocol UDP -LocalPort 2055 -RemoteAddress ROUTER_ADDRESS -Action Allow -Profile Private
   ```

   If Windows also asks whether to allow Python, allow it on **private
   networks only**. Do not choose **Cancel**: Windows then adds rules that
   block Python, and a block rule overrides the rule above. Allowing it lets
   any program run by that Python receive data from your home network.

   If the page keeps waiting for data while `softflowd` is running, list the
   rules that block Python, also as administrator:

   ```powershell
   $blocked = Get-NetFirewallApplicationFilter | Where-Object Program -like '*\python*.exe' | Get-NetFirewallRule | Where-Object { $_.Direction -eq 'Inbound' -and $_.Action -eq 'Block' }
   $blocked | Format-Table DisplayName, Profile, Enabled
   ```

   If they are there because of that prompt, remove them with
   `$blocked | Remove-NetFirewallRule`, then start recording again and allow
   Python if Windows asks.

   To remove the rule for port 2055 later, run
   `Remove-NetFirewallRule -DisplayName "Traffic Obliterator NetFlow"`.

4. In LuCI, under **Network > Firewall**, turn off software and hardware flow
   offloading, then restart the router. With offloading on, `softflowd` can
   miss large transfers. Turning it off can slow down a very fast connection.

To record, press **Start recording** in the **Destinations** tab. The first
data can take a minute or two. When you are done, press **Stop recording**
before you close the dashboard window. Closing the window can end the app
before it stops `softflowd`, which then keeps running. The tab shows this
after the next sync, with a button to stop it.

The router account must be allowed to start and stop services in LuCI. If it
is not, the tab says so, and you can start and stop `softflowd` in LuCI under
**System > Startup**. The records travel over your home network unencrypted.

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
    netdash/netflow.py          records destinations from OpenWrt's softflowd
    netdash/saved_login.py      the OpenWrt login, if you let the app save it
    tests/                      python -m unittest discover -s tests -t .

## Supporting another router

The core only sees the normalized records in `netdash/adapters/base.py`
(Device, DhcpLease, DeviceTraffic, Connection, Flow, AppUsage). To add a router family:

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

An adapter with only DHCP leases, or leases and device traffic, gets its
own short page. For any other reduced set the page does not hide sections
yet: without app usage or blocked flows, the traffic and blocked sections
would show "No data" and zero. Adapt the page before using it with such a
router.

The connection test saves `data/probe_result.json`, which contains
samples of your router's answers: device names and addresses. Do not
attach it to a public issue.

## License

MIT. See [LICENSE](LICENSE).
