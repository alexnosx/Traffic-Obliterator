"""Makes sure credentials go only to the router the user trusted.

A home router usually has a self-signed certificate, which proves
nothing by itself. So the user confirms it once, its fingerprint is kept
in data/ on this computer, and every later connection must present the
same certificate before a single byte of the request is sent."""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import ssl
import sys
import urllib.request
from typing import Optional
from urllib.parse import urlsplit

from . import config
from .adapters.base import WrongRouter

FILE_NAME = "trusted_routers.json"
REPLACE_WORDS = "trust new router"
CONNECTION_TEST = "Test Router Connection" if os.name == "nt" else "python3 -m netdash.probe"

NOT_SENT = "Your API key was not sent."
WRONG_ROUTER = (
    "This is not the router you trusted. " + NOT_SENT + " You are probably on another "
    "network. Connect to your home network and try again. If you replaced or reset your "
    "router, run %s to trust the new one." % CONNECTION_TEST)
NOT_TRUSTED_YET = (
    "This computer has not been told to trust this router yet. " + NOT_SENT
    + " Run %s and answer its question." % CONNECTION_TEST)


def fingerprint(der: bytes) -> str:
    return hashlib.sha256(der).hexdigest()


def readable(value: str) -> str:
    """In groups of four, so two fingerprints can be compared by eye."""
    return " ".join(value[i:i + 4] for i in range(0, len(value), 4)).upper()


def _address(host: str, port: Optional[int]) -> str:
    return "%s:%d" % (host.lower(), port or 443)


def _trusted() -> dict:
    """Address to fingerprint. A missing or damaged file trusts nothing."""
    try:
        saved = json.loads((config.DATA_DIR / FILE_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return saved if isinstance(saved, dict) else {}


def _save(address: str, value: str) -> None:
    config.DATA_DIR.mkdir(exist_ok=True)
    path = config.DATA_DIR / FILE_NAME
    draft = path.with_suffix(".tmp")
    draft.write_text(json.dumps({**_trusted(), address: value}, indent=2), encoding="utf-8")
    draft.replace(path)


def _context() -> ssl.SSLContext:
    # No certificate authority vouches for a self-signed certificate. The
    # connection still proves that the other end holds its private key,
    # so copying the router's certificate does not help an impostor.
    return ssl._create_unverified_context()


class _TrustedConnection(http.client.HTTPSConnection):
    """connect() runs before the request is written. Raising here means
    that nothing, not even the address asked for, is sent."""

    def connect(self):
        super().connect()
        expected = _trusted().get(_address(self.host, self.port))
        if expected != fingerprint(self.sock.getpeercert(binary_form=True) or b""):
            self.close()
            raise WrongRouter(WRONG_ROUTER if expected else NOT_TRUSTED_YET)


class TrustedHTTPSHandler(urllib.request.HTTPSHandler):
    """For urllib: https only to a router whose certificate is trusted."""

    def __init__(self):
        super().__init__()
        self._trust_context = _context()

    def https_open(self, req):
        return self.do_open(_TrustedConnection, req, context=self._trust_context)


def can_ask() -> bool:
    return sys.stdin is not None and sys.stdin.isatty()


def _ask(question: str, expected: str) -> bool:
    try:
        return " ".join(input(question).lower().split()) == expected
    except EOFError:
        return False


def _shown_certificate(host: str, port: int) -> Optional[str]:
    """The fingerprint the other end shows, or None when nothing answers.
    Opens a connection and closes it; no request is made."""
    connection = http.client.HTTPSConnection(host, port, timeout=20, context=_context())
    try:
        connection.connect()
        return fingerprint(connection.sock.getpeercert(binary_form=True) or b"")
    except OSError:
        return None
    finally:
        connection.close()


def ensure(url: str, replace: bool = False) -> None:
    """Called once at the start, before anything is read from the router.
    Asks about a router this computer does not know. A different router
    than the trusted one stops the program; only with replace, which the
    connection test uses, can the user accept it."""
    parts = urlsplit(url)
    host, port = parts.hostname or "", parts.port or 443
    shown = _shown_certificate(host, port)
    if shown is None:
        return  # nothing answers: the first query reports that
    address = _address(host, port)
    trusted = _trusted().get(address)
    if shown == trusted:
        return
    if trusted and not replace:
        raise SystemExit(WRONG_ROUTER)
    if not can_ask():
        raise SystemExit(WRONG_ROUTER if trusted else NOT_TRUSTED_YET)
    if trusted:
        print("This is not the router you trusted before.\n")
        print("  Address:          %s" % url)
        print("  Trusted before:   %s" % readable(trusted))
        print("  Answering now:    %s\n" % readable(shown))
        print("Your API key has not been sent.")
        print("Accept it only if you replaced or reset your router, and you are on your")
        print("own home network.")
        accepted = _ask('Type "%s" to accept it, or press Enter to stop: ' % REPLACE_WORDS,
                        REPLACE_WORDS)
    else:
        print("This computer has not connected to this router before.\n")
        print("  Address:      %s" % url)
        print("  Fingerprint:  %s\n" % readable(shown))
        print("Your API key has not been sent yet.")
        accepted = _ask("Are you on your own home network? Type yes to trust this router: ",
                        "yes")
    if not accepted:
        raise SystemExit("Stopped. " + NOT_SENT)
    _save(address, shown)
    print("Trusted. You will not be asked again for this router.\n")
