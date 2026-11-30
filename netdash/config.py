"""Loads config.json from the project folder."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"
DATA_DIR = ROOT / "data"


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        raise SystemExit(
            "config.json is missing. Copy config.example.json to config.json "
            "and fill in your router details."
        )
    try:
        config = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise SystemExit("config.json is not valid JSON: %s" % exc)
    # The router's own settings, credentials included, are checked by
    # its adapter.
    if not isinstance(config.get("router"), dict):
        raise SystemExit('config.json needs a "router" section. See config.example.json.')
    return config
