"""Adapter registry. To add a router: create a module in this folder
with a RouterAdapter subclass, then add one line to ADAPTERS."""
from __future__ import annotations

import importlib

from .base import RouterAdapter

ADAPTERS = {
    "unifi": "netdash.adapters.unifi:UniFiAdapter",
    "openwrt": "netdash.adapters.openwrt:OpenWrtAdapter",
}


def load_adapter(router_config: dict) -> RouterAdapter:
    name = router_config.get("adapter", "")
    if name not in ADAPTERS:
        known = ", ".join(sorted(ADAPTERS))
        raise SystemExit(
            'Unknown router adapter "%s" in config.json. Available: %s' % (name, known)
        )
    module_name, class_name = ADAPTERS[name].split(":")
    cls = getattr(importlib.import_module(module_name), class_name)
    return cls(router_config)
