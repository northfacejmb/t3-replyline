"""User settings (~/.config/replyline/config.json) merged over defaults.

Read on every request, so edits apply without a restart. Never put keys here:
secrets live in the OS keychain or secrets.json (see replyline.secrets).
"""

from __future__ import annotations

import json
from pathlib import Path

from replyline import paths

DEFAULTS: dict = {
    "server": {"port": 5188, "publicUrl": ""},  # publicUrl: the Tailscale https URL the phone loads
    "context": {"yellow": "60%", "red": "80%"},  # tokens, or a % of the model's window
    "cache": {"showAfterMin": 15, "yawnMin": 10},  # hide while obviously warm; 🥱 near expiry
    "audio": {"stopOnNewMessage": True},
    "show": {"on": ["phone"]},  # phone | desktop
    "tts": {"engine": "kokoro", "voice": "bm_fable", "speed": 1.2},
}


def config_file() -> Path:
    return paths.config_dir() / "config.json"


def load() -> dict:
    """Defaults with the user's file merged on top (one level deep)."""
    cfg = json.loads(json.dumps(DEFAULTS))
    try:
        for k, v in json.loads(config_file().read_text()).items():
            cfg[k] = {**cfg.get(k, {}), **v} if isinstance(v, dict) and isinstance(cfg.get(k), dict) else v
    except (OSError, ValueError):
        pass
    return cfg


def page_config(cfg: dict | None = None) -> dict:
    """The part of the config the widget page may see (no server or TTS details)."""
    cfg = cfg or load()
    return {k: cfg[k] for k in ("context", "cache", "audio")}
