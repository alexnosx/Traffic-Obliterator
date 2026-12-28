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

The first start shows the fingerprint of your router's certificate and
asks whether you are on your own home network. Answer yes only there.
Your key is not sent before that, and you are asked once per computer.

The dashboard syncs with the router, then opens at
`http://127.0.0.1:8377/` in your browser. Close its window, or stop the
command, to stop it.

`config.json` holds your router key and `data/` holds your network
history. Both are listed in `.gitignore`. Do not share either one.

## Daily report (optional, Windows only)

Once a day, between 11:00 and 12:00, Windows can start a short run that
syncs and looks at yesterday. If there is something to mention, a
notification says how many things, without details. Click it to read the
page.

- **Install:** at home, double-click `Install Daily Report.bat`. It
  remembers your router's hardware address as "home".
- **Remove:** double-click `Remove Daily Report.bat`.
- It does nothing on another network, outside that hour, or on a quiet
  day. If the computer is off for the whole hour, that day is skipped.
- Blocks by your own rules are listed but never cause a report alone.
- If yesterday could not be read, it says so once and tries again until
  noon.
- Windows shows the notification under the name "Windows PowerShell".
- After moving this folder or updating Python, install it again. After
  replacing the router, run the connection test first.

## Limits

- **No destinations.** The UniFi Dream Router logs blocked connections
  only, so the dashboard cannot say which sites a device visited.
- **It only collects while it is open**, or once a day if you install
  the daily report. Nothing else runs in the background.
  The router keeps hourly application data for about 7 days and blocked
  traffic for about 2 weeks, so open it at least weekly to avoid gaps.
- **The router API it uses is undocumented.** A UniFi update can change
  it without notice.
- **This computer only.** The page answers only on this computer, and
  there is no login.

## Privacy and security

- Every request to the router is a read. Nothing changes router
  settings.
- The key is only ever sent to the router you confirmed on the first
  start, over https, and never through a redirect. Every connection is
  checked before the key is sent. If another device answers at that
  address, for example on another network, the dashboard stops and sends
  nothing.
- If you replaced or reset your router, run the connection test. Only
  the connection test can accept a new router.
- With `verify_tls` set to true, the normal certificate check is used
  instead. It needs a certificate your computer already trusts, which
  UniFi consoles do not have out of the box.
- The page loads nothing from the internet and runs no outside scripts.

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

## Layout

    netdash/adapters/base.py    the contract every router adapter implements
    netdash/adapters/unifi.py   Ubiquiti UniFi adapter
    netdash/trust.py            sends the key only to the router you confirmed
    netdash/probe.py            read-only connection test
    netdash/collector.py        one sync run: python -m netdash.collector
    netdash/store.py            the local database, data/netdash.db
    netdash/survey.py           rules that raise flags, the report, summaries
    netdash/analysis.py         evidence for one flag and local model analysis
    netdash/daily.py            the daily report: python -m netdash.daily
    netdash/windows.py          its notification and Windows schedule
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

The page does not hide sections yet. On a router without app usage or
blocked flows, the traffic and blocked sections would show "No data"
and zero. Adapt the page before using it with such a router.

The connection test saves `data/probe_result.json`, which contains
samples of your router's answers: device names and addresses. Do not
attach it to a public issue.

## License

MIT. See [LICENSE](LICENSE).
