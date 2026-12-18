"""The router username and password, kept between starts if the user agrees.

On Windows they are encrypted with DPAPI, whose key belongs to the Windows
account: another user or computer cannot read them, but any program this
user runs still can. Elsewhere they are plain text that only this user can
read. The file is outside the project, so it cannot be committed.
"""
from __future__ import annotations

import base64
import ctypes
import json
import os
import sys
from pathlib import Path
from typing import Optional, Tuple

DEFAULT_PATH = Path.home() / ".traffic-obliterator" / "env"
ENCRYPTS = sys.platform == "win32"


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.POINTER(ctypes.c_char))]


def _dpapi(function_name: str, data: bytes) -> bytes:
    """Call CryptProtectData or CryptUnprotectData, or raise OSError."""
    function = getattr(ctypes.WinDLL("crypt32", use_last_error=True), function_name)
    function.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                         ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_Blob)]
    function.restype = ctypes.c_int
    free = ctypes.WinDLL("kernel32").LocalFree
    free.argtypes, free.restype = [ctypes.c_void_p], ctypes.c_void_p
    buffer = ctypes.create_string_buffer(data, len(data))
    source = _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    result = _Blob()
    no_prompts = 1  # CRYPTPROTECT_UI_FORBIDDEN
    if not function(ctypes.byref(source), None, None, None, None, no_prompts, ctypes.byref(result)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        free(result.data)


def path_from(setting) -> Path:
    """The file that "env_file" in config.json names. It may start with
    ~ or a variable such as %USERPROFILE%."""
    if setting is None:
        return DEFAULT_PATH
    path = Path(os.path.expanduser(os.path.expandvars(setting))) if isinstance(setting, str) else None
    if path is None or not path.is_absolute():
        raise SystemExit('config.json: "env_file" must be a full path, for example '
                         '"~/.traffic-obliterator/env".')
    return path


def load(path: Path) -> Tuple[Optional[str], Optional[str]]:
    """The saved username and password, each None if it is not usable."""
    try:
        saved = json.loads(path.read_text(encoding="utf-8-sig"))
        encrypted = isinstance(saved, dict) and "encrypted" in saved
        if encrypted:
            if not ENCRYPTS or not isinstance(saved["encrypted"], str):
                return None, None
            saved = json.loads(_dpapi("CryptUnprotectData",
                                      base64.b64decode(saved["encrypted"], validate=True)))
    except (OSError, ValueError):
        return None, None
    if not isinstance(saved, dict):
        return None, None
    username, password = (value if isinstance(value, str) and value.strip() else None
                          for value in (saved.get("username"), saved.get("password")))
    if ENCRYPTS and not encrypted and password is not None:
        # Written by hand or by an earlier version.
        try:
            save(path, username, password)
        except OSError as exc:
            print("Could not encrypt the saved login (%s). It is still plain text."
                  % type(exc).__name__)
    return username, password


def save(path: Path, username: Optional[str], password: str) -> None:
    content = {"username": username, "password": password}
    if ENCRYPTS:
        content = {"encrypted": base64.b64encode(
            _dpapi("CryptProtectData", json.dumps(content).encode("utf-8"))).decode("ascii")}
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # The mode keeps other users out on macOS and Linux. On Windows the
    # file inherits the permissions of its folder.
    handle = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(handle, "w", encoding="utf-8") as file:
        json.dump(content, file, indent=2)
