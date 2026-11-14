"""API keys. Agent A implements; others call only these functions.

Store order: OS keychain (`keyring`, service "replyline") -> 0600 ~/.config/replyline/secrets.json.
A stored value may be a reference instead of the key: `env:NAME`, `op://vault/item/field`, `cmd:<shell command>`.
Keys never go in config.json, logs, or the widget page.
"""

from __future__ import annotations


def get(name: str) -> str | None:
    """Resolve a secret (following references). None when unset."""
    raise NotImplementedError


def set_value(name: str, value: str) -> str:
    """Store a literal key. Returns where it went: "keychain" or "file"."""
    raise NotImplementedError


def set_ref(name: str, ref: str) -> None:
    """Store a reference (env:/op:///cmd:) instead of the key."""
    raise NotImplementedError


def delete(name: str) -> None:
    raise NotImplementedError


def describe(name: str) -> dict:
    """Safe summary for doctor/config: {"set": bool, "store": ..., "ref": ... or None, "masked": "sk-…abcd"}."""
    raise NotImplementedError
