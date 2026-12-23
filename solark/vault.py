"""Keys and sign-ins, encrypted with Windows DPAPI so only this Windows account can read them."""
import json
import os
import threading

import win32crypt

from . import config

_lock = threading.Lock()


def _path():
    return config.DATA / "vault.bin"


def _read() -> dict:
    try:
        blob = _path().read_bytes()
    except FileNotFoundError:
        return {}
    return json.loads(win32crypt.CryptUnprotectData(blob, None, None, None, 0)[1])


def get(name: str) -> str | None:
    with _lock:
        return _read().get(name)


def put(name: str, value: str | None) -> None:
    with _lock:
        items = _read()
        if value is None:
            items.pop(name, None)
        else:
            items[name] = value
        blob = win32crypt.CryptProtectData(json.dumps(items).encode(), "Solark", None, None, None, 0)
        temp = _path().with_suffix(".tmp")
        temp.write_bytes(blob)
        temp.replace(_path())


def openrouter_key() -> str | None:
    config.load_env()
    return get("openrouter") or os.environ.get("OPENROUTER_API_KEY")


def gemini_key() -> str | None:
    config.load_env()
    return get("gemini") or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
