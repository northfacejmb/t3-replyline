"""Dotted-key reads and writes of ~/.config/replyline/config.json. Only the user's file is written, not defaults."""

from __future__ import annotations

import json
from typing import Any

from replyline import config
from replyline.setup.runner import Runner

# Machine-specific: never copied by `config push`.
LOCAL_KEYS = ("server.publicUrl", "server.port", "tts.kokoro.model", "tts.kokoro.voices", "tts.piper.dir", "machines")
_MISSING = object()


def read_user(runner: Runner) -> dict:
    text = runner.read(config.config_file())
    try:
        data = json.loads(text) if text and text.strip() else {}
    except ValueError as e:
        raise ValueError(f"{config.config_file()}: not valid JSON ({e})") from e
    return data if isinstance(data, dict) else {}


def write_user(data: dict, runner: Runner) -> None:
    runner.write(config.config_file(), json.dumps(data, indent=2) + "\n")


def get(data: dict, key: str, default: Any = _MISSING) -> Any:
    cur: Any = data
    for part in key.split("."):
        if not isinstance(cur, dict) or part not in cur:
            if default is _MISSING:
                raise KeyError(key)
            return default
        cur = cur[part]
    return cur


def set_(data: dict, key: str, value: Any) -> dict:
    parts = key.split(".")
    cur = data
    for part in parts[:-1]:
        if not isinstance(cur.get(part), dict):
            cur[part] = {}
        cur = cur[part]
    cur[parts[-1]] = value
    return data


def unset(data: dict, key: str) -> dict:
    parts = key.split(".")
    cur: Any = data
    for part in parts[:-1]:
        cur = cur.get(part) if isinstance(cur, dict) else None
    if isinstance(cur, dict):
        cur.pop(parts[-1], None)
    return data


def parse_value(raw: str) -> Any:
    """JSON when it parses (numbers, true, lists, objects), else the raw string."""
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def update(changes: dict[str, Any], runner: Runner) -> dict:
    data = read_user(runner)
    for k, v in changes.items():
        set_(data, k, v)
    write_user(data, runner)
    return data


def shareable(data: dict) -> dict:
    """The user's config minus machine-specific keys."""
    data = json.loads(json.dumps(data))
    for k in LOCAL_KEYS:
        unset(data, k)
    return data


def deep_merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def import_(incoming: dict, runner: Runner) -> dict:
    """Merge config pushed from another machine; this machine's local keys win."""
    mine = read_user(runner)
    merged = deep_merge(mine, shareable(incoming))
    write_user(merged, runner)
    return merged


def merged_view() -> dict:
    return config.load()
