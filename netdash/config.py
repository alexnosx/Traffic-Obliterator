"""Loads config.json from the project folder."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"
DATA_DIR = ROOT / "data"
PLACEHOLDER = "PASTE_YOUR_API_KEY_HERE"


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
    router = config.get("router") or {}
    if router.get("api_key", PLACEHOLDER) in ("", PLACEHOLDER):
        raise SystemExit(
            "No API key yet. Open config.json and replace %s with the key "
            "from your router." % PLACEHOLDER
        )
    return config
