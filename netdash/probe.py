"""Read-only connection test. Run via "Test Router Connection.bat"."""
from __future__ import annotations

import json
import sys

from .adapters import load_adapter
from .config import DATA_DIR, load_config


def main() -> int:
    config = load_config()
    adapter = load_adapter(config["router"])
    print("Router adapter : %s" % adapter.label)
    print("Testing        : %s (read-only)\n" % config["router"].get("host"))
    result = adapter.probe()

    for check in result["checks"]:
        if check["ok"]:
            count = "" if check["count"] is None else " (%d items)" % check["count"]
            line = "OK%s" % count
        elif check["status"] is None:
            line = "NO ANSWER  %s" % check["error"][:70]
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
        print("  %-28s %s" % (label, "available" if verdict[key] else "NOT available"))
    print("")
    for label, value in result.get("findings", {}).items():
        print("  %-28s %s" % (label, value))
    print("\nSaved details to %s" % out)
    print("The API key is not stored in that file.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
