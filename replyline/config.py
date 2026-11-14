"""User settings (~/.config/replyline/config.json) merged over defaults.

Read on every request, so edits apply without a restart. Never put keys here:
secrets live in the OS keychain or secrets.json (see replyline.secrets).
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from replyline import paths

DEFAULTS: dict = {
    "server": {"port": 5188, "publicUrl": ""},  # publicUrl: the Tailscale https URL the phone loads
    "context": {"yellow": "60%", "red": "80%"},  # tokens, or a % of the model's window
    # minutes, or a % of the turn's cache TTL (T3 reports it for Claude: 5 min or 1 h).
    # showAfterMin: idle time before the small row shows the clock; yawnMin: time left when 🥱 shows.
    "cache": {"showAfterMin": "25%", "yawnMin": "17%"},
    "audio": {"stopOnNewMessage": True},
    "show": {"on": ["phone"]},  # phone | desktop
    # voices are "<engine>:<voice>"; engine settings go in tts.<engine> (see replyline.tts)
    "tts": {"default": "kokoro:bm_fable", "favorites": ["kokoro:bm_fable"], "kokoro": {"speed": 1.2}},
}
_write = threading.Lock()


def config_file() -> Path:
    return paths.config_dir() / "config.json"


def merge(base: dict, over: dict) -> dict:
    """`over` merged into a copy of `base`; nested dicts merge, everything else replaces."""
    out = dict(base)
    for k, v in over.items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def user_file() -> dict:
    try:
        data = json.loads(config_file().read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def load() -> dict:
    """Defaults with the user's file merged on top."""
    return merge(json.loads(json.dumps(DEFAULTS)), user_file())


def update(patch: dict) -> dict:
    """Merge `patch` into the user's file (atomic write) and return the new full config."""
    with _write:
        _save(merge(user_file(), patch))
    return load()


def unset(section: str, keys: tuple[str, ...]) -> dict:
    """Drop `section.<key>` from the user's file so the defaults apply again; return the new full config."""
    with _write:
        data = user_file()
        sec = data.get(section)
        if isinstance(sec, dict):
            for k in keys:
                sec.pop(k, None)
            if not sec:
                data.pop(section)
        _save(data)
    return load()


def _save(data: dict) -> None:
    """Atomic write of the user's file. Hold `_write`."""
    f = config_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f".{f.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(f)


def page_config(cfg: dict | None = None) -> dict:
    """The part of the config the widget page may see (no server or TTS details; voice ids only)."""
    cfg = cfg or load()
    out = {k: cfg[k] for k in ("context", "cache", "audio")}
    out["voices"] = {"favorites": list(cfg["tts"].get("favorites") or []), "default": cfg["tts"].get("default")}
    return out
