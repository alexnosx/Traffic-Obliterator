# Traffic Obliterator agent instructions

For any AI agent working in this repository. CLAUDE.md contains only
@AGENTS.md, so the rules live here, once.

## Read before work

- [README.md](README.md) says what the dashboard does, how to set it up and its limits.
- [ARCHITECTURE.md](ARCHITECTURE.md) owns how the system works and the measurements taken on the real router.
- [PLAN.md](PLAN.md) owns the phases, gates, open decisions, and every review finding with whether it was taken and why.
- [Modular-router-implementation-plan.md](Modular-router-implementation-plan.md) owns the work on other router families.
- [docs/how-it-was-built/](docs/how-it-was-built/README.md) holds finished reviews: history, not instructions.
- Keep one source per fact and link to it.

## Decisions and authorization

- Alex decides. When a choice changes scope, approach or safety, stop and ask with options and a recommendation; routine choices need no question.
- When Alex pushes back, re-examine the work instead of defending it.
- Never commit, push, amend, rewrite history, tag, publish, or change the repository's visibility without explicit authorization for that action; approval for one action never covers another.
- One agent builds a piece of work and another reviews it, and the builder never approves its own work.
- The review bar is the rule in PLAN.md: take a finding only if, without it, the page would show wrong data, a run would break, or the key or the data would leak.
- Start simple and robust, and when the work gets complicated, stop and ask before building more.

## Principles to preserve

- Only read from the router: never send a request that changes a router setting. The one exception, approved by Alex on 2026-12-19, is starting and stopping the `softflowd` service on OpenWrt for the recording button.
- Nothing leaves the computer: the page answers on 127.0.0.1 only, and model analysis runs on a local Ollama model.
- Rules detect, the model explains, Alex decides: no model output ever triggers an action.
- The core sees only the records in `netdash/adapters/base.py`; router-specific details stay in that router's adapter.
- Python standard library only: no third-party package without Alex's approval.
- Background collection, access from other machines and cloud models wait for Alex's decision.
- NetFlow is recorded from OpenWrt only, after Alex presses Start recording and while the dashboard is open. The app starts `softflowd` only for that button, and stops it for the stop buttons or when it is ended with Ctrl+C during a recording. Closing the console window does not stop it. It never installs, configures or enables it, and never changes flow offloading or the firewall.

## Data and secrets

- `config.json` holds the router key and `data/` holds the real network history: never print the key, and never track either.
- `~/.traffic-obliterator/env` (or the file `env_file` names) may hold the router login: never open it, print it or load it in a script.
- Before every commit, check the staged diff for the key, MAC addresses, LAN addresses and real device names.
- Tests, fixtures and screenshots use invented households only.
- Tests never touch the real `config.json`, `data/` or saved login: point them at a temporary folder and remove it afterwards.
- A check on real data runs on a copy of `data/netdash.db`, never on the database itself.

## Verification and reporting

- Write the failing test first, watch it fail for the expected reason, then implement.
- Run the whole suite before claiming success: `py -3 -m unittest discover -s tests -t .` on Windows, `python3 -m unittest discover -s tests -t .` elsewhere.
- Say what was verified and what was not, and never describe untested behavior as working.
- Report what changed, the checks run with their results, what is still unverified, and whether anything was committed or pushed.
- Write plain English in short sentences, with no en or em dashes.
