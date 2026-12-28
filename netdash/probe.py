"""Read-only connection test. Run via "Test Router Connection.bat"."""
from __future__ import annotations

import json
import sys

from .adapters import load_adapter
from .adapters.base import WrongRouter
from .config import DATA_DIR, load_config


def main() -> int:
    config = load_config()
    adapter = load_adapter(config["router"])
    print("Router adapter : %s" % adapter.label)
    print("Testing        : %s (read-only)\n" % config["router"].get("host"))
    adapter.ensure_trusted(replace=True)
    try:
        result = adapter.probe()
    except WrongRouter as exc:
        raise SystemExit(str(exc))

    for check in result.get("checks", []):
        if check["ok"]:
            count = check.get("count")
            line = "OK" + ("" if count is None else " (%d items)" % count)
        elif check.get("status") is None:
            line = "NO ANSWER  %s" % (check.get("error") or "")[:70]
        else:
            line = "HTTP %s" % check["status"]
        print("  %-52s %s" % (check["purpose"], line))

    DATA_DIR.mkdir(exist_ok=True)
    out = DATA_DIR / "probe_result.json"
    out.write_text(json.dumps(result, indent=2), encoding="utf-8")

    print("")
    if not result["reachable"]:
        print("Could not reach the router. Check the host in config.json and")
        print("that this computer is on the home network.")
        return 1
    verdict = result["verdict"]
    labels = (("devices", "Device list"),
              ("flows", "Where each device calls"),
              ("blocked_flows", "Blocked traffic"),
              ("app_usage", "Usage by application"))
    for key, label in labels:
        if key in verdict:  # a router family reports only what it tested
            print("  %-28s %s" % (label, "available" if verdict[key] else "NOT available"))
    print("")
    for label, value in result.get("findings", {}).items():
        print("  %-28s %s" % (label, value))
    print("\nSaved details to %s" % out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
