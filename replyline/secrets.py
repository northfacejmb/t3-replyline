"""API keys. Agent A implements; others call only these functions.

Store order: OS keychain (`keyring`, service "replyline") -> 0600 ~/.config/replyline/secrets.json.
A stored value may be a reference instead of the key: `env:NAME`, `op://vault/item/field`, `cmd:<shell command>`.
Keys never go in config.json, logs, or the widget page.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
from pathlib import Path
from types import ModuleType

from replyline import paths

SERVICE = "replyline"
REF_PREFIXES = ("env:", "op://", "cmd:")


def secrets_file() -> Path:
    return paths.config_dir() / "secrets.json"


def _keyring() -> ModuleType | None:
    try:
        import keyring

        return keyring
    except Exception:  # noqa: BLE001
        return None


def _kc_get(name: str) -> str | None:
    kr = _keyring()
    try:
        return kr.get_password(SERVICE, name) if kr else None
    except Exception:  # noqa: BLE001 — no backend, locked keychain, …
        return None


def _kc_set(name: str, value: str) -> bool:
    kr = _keyring()
    with contextlib.suppress(Exception):
        if kr:
            kr.set_password(SERVICE, name, value)
            return True
    return False


def _kc_delete(name: str) -> None:
    kr = _keyring()
    with contextlib.suppress(Exception):
        if kr and kr.get_password(SERVICE, name) is not None:
            kr.delete_password(SERVICE, name)


def _file_read() -> dict:
    try:
        data = json.loads(secrets_file().read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _file_write(data: dict) -> None:
    f = secrets_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(data, fh, indent=2)
    os.chmod(tmp, 0o600)
    tmp.replace(f)


def _stored(name: str) -> tuple[str | None, str | None]:
    """(raw stored value, store)."""
    v = _kc_get(name)
    if v:
        return v, "keychain"
    v = _file_read().get(name)
    return (v, "file") if isinstance(v, str) and v else (None, None)


def _store(name: str, value: str) -> str:
    if _kc_set(name, value):
        data = _file_read()
        if data.pop(name, None) is not None:
            _file_write(data)
        return "keychain"
    data = _file_read()
    data[name] = value
    _file_write(data)
    return "file"


def is_ref(value: str) -> bool:
    return value.startswith(REF_PREFIXES)


def resolve(value: str) -> str | None:
    """A literal key as is; a reference followed. None when it resolves to nothing."""
    try:
        if value.startswith("env:"):
            out = os.environ.get(value[4:], "")
        elif value.startswith("op://"):
            r = subprocess.run(["op", "read", value], capture_output=True, text=True, timeout=30, check=False)
            out = r.stdout if r.returncode == 0 else ""
        elif value.startswith("cmd:"):
            r = subprocess.run(value[4:], shell=True, capture_output=True, text=True, timeout=30, check=False)
            out = r.stdout if r.returncode == 0 else ""
        else:
            out = value
    except (OSError, subprocess.SubprocessError):
        return None
    return out.strip() or None


def get(name: str) -> str | None:
    """Resolve a secret (following references). None when unset."""
    v, _ = _stored(name)
    return resolve(v) if v else None


def set_value(name: str, value: str) -> str:
    """Store a literal key. Returns where it went: "keychain" or "file"."""
    value = value.strip()
    if not value:
        raise ValueError("empty key")
    if is_ref(value):
        raise ValueError("that is a reference; use set_ref")
    return _store(name, value)


def set_ref(name: str, ref: str) -> None:
    """Store a reference (env:/op:///cmd:) instead of the key."""
    ref = ref.strip()
    if not is_ref(ref):
        raise ValueError(f"a reference starts with one of: {', '.join(REF_PREFIXES)}")
    _store(name, ref)


def delete(name: str) -> None:
    _kc_delete(name)
    data = _file_read()
    if data.pop(name, None) is not None:
        _file_write(data)


def mask(value: str) -> str:
    if len(value) < 12:
        return "…" + value[-2:]
    return value[:3] + "…" + value[-4:]


def describe(name: str) -> dict:
    """Safe summary for doctor/config: {"set": bool, "store": ..., "ref": ... or None, "masked": "sk-…abcd"}."""
    v, store = _stored(name)
    if not v:
        return {"set": False, "store": None, "ref": None, "masked": None}
    if is_ref(v):
        return {"set": True, "store": store, "ref": v, "masked": None}
    return {"set": True, "store": store, "ref": None, "masked": mask(v)}
