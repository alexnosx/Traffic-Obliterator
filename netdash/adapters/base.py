"""The contract every router adapter implements.

The dashboard core (database, report, web page) only ever sees the
normalized records defined here. Supporting a new router brand means
writing one file in this folder that turns that router's data into
these records. Nothing else in the project needs to change.

An adapter declares which capabilities its router can deliver. The
dashboard hides the sections a router cannot feed instead of failing.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Iterable, List, Optional

# Capability flags
CAP_DEVICES = "devices"            # list of devices on the network
CAP_FLOWS = "flows"                # allowed traffic: who called where
CAP_APP_USAGE = "app_usage"        # per-device usage by application
CAP_BLOCKED = "blocked_flows"      # flows the router's firewall blocked
CAP_BACKFILL = "history_backfill"  # router keeps history we can fetch later


@dataclass
class Device:
    mac: str
    name: str = ""
    ip: str = ""
    vendor: str = ""
    kind: str = ""          # phone, laptop, tv, camera, speaker, ...
    link: str = ""          # wifi or wired
    band: str = ""          # 2.4, 5, 6 (GHz) for wifi devices
    signal_dbm: Optional[int] = None
    online: bool = True
    first_seen_ms: int = 0          # as the router remembers it, 0 if unknown
    last_seen_ms: int = 0


@dataclass
class Flow:
    """The dest_* fields are the remote side in both directions; the
    local device is always device_mac."""
    flow_id: str                    # stable id, unique within the router
    ts_ms: int                      # when the connection happened
    device_mac: str
    dest_host: str = ""             # hostname if the router knows it
    dest_ip: str = ""
    dest_port: Optional[int] = None
    protocol: str = ""              # tcp, udp, ...
    service: str = ""               # https, dns, imaps, ...
    country: str = ""
    bytes_up: int = 0
    bytes_down: int = 0
    direction: str = "out"          # out, in, local
    action: str = "allowed"         # allowed or blocked
    policy: str = ""                # rule that blocked it, if any
    count: int = 1                  # repeats the router folded into this flow


@dataclass
class AppUsage:
    device_mac: str
    app_key: str                    # opaque and stable, made by the adapter
    app: str                        # display name
    category: str = ""
    bytes_up: int = 0
    bytes_down: int = 0
    activity_seconds: int = 0
    start_ms: int = 0
    end_ms: int = 0


class RouterError(Exception):
    """The router did not answer a query. Never reported as empty data."""


class WrongRouter(Exception):
    """The device that answered is not the router the user trusted, so no
    credentials were sent. The text is written for the user. Not a
    RouterError: code that carries on after a failed query must not carry
    on after this."""


class RouterAdapter(ABC):
    name = "base"                   # value used in config.json
    label = "Base adapter"          # shown to people
    capabilities: frozenset = frozenset()
    # Block policies that fire constantly and mean nothing on their own.
    # The page folds them away.
    routine_policies: frozenset = frozenset()

    def __init__(self, config: dict):
        self.config = config

    def ensure_trusted(self, replace: bool = False) -> None:
        """Called once at the start, before the first query. An adapter
        that sends credentials makes sure here that the user trusts the
        router that answers, see netdash/trust.py. Stops the program when
        the user does not. replace is set only by the connection test."""

    @abstractmethod
    def probe(self) -> dict:
        """Read-only connection test. Returns a report of what this
        router exposes, used to confirm capabilities before first use.

        Required: "reachable" (bool) and "verdict", a dict from a
        capability name above to True or False, holding only the
        capabilities this probe tested. Optional: "checks", a list of
        {"purpose", "ok", "count", "status", "error"} (count, status and
        error may be missing or None), and "findings", a dict of label
        to value. The whole report is printed and saved to data/, so it
        must never contain credentials."""

    def get_devices(self) -> List[Device]:
        raise NotImplementedError

    def get_flows(self, since_ms: int, until_ms: int) -> Iterable[Flow]:
        raise NotImplementedError

    def get_app_usage(self, since_ms: int, until_ms: int) -> List[AppUsage]:
        raise NotImplementedError
