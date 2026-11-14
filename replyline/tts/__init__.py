"""Text-to-speech adapters.

Every engine turns ONE sentence into (samples, rate): a 1-D float32 numpy array in
[-1, 1] and its sample rate. Engines are built from the `tts` block of the config.
To add one: subclass Engine in a new module, register it in ENGINES, add tests.
"""

from __future__ import annotations

import threading
from collections.abc import Callable

import numpy as np


class Engine:
    name = "base"

    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg

    def key(self) -> str:
        """Everything that changes the audio for the same sentence (cache key)."""
        return f"{self.name}|{self.cfg.get('voice')}|{self.cfg.get('speed')}"

    def warm(self) -> None:
        """Load models ahead of the first request (optional)."""

    def synth(self, sentence: str) -> tuple[np.ndarray, int]:
        raise NotImplementedError


def _kokoro(cfg: dict) -> Engine:
    from replyline.tts.kokoro import Kokoro

    return Kokoro(cfg)


ENGINES: dict[str, Callable[[dict], Engine]] = {"kokoro": _kokoro}

_engine: Engine | None = None
_engine_key = ""
_lock = threading.Lock()


def engine(cfg: dict) -> Engine:
    """The engine for this `tts` config; rebuilt only when the config changes."""
    global _engine, _engine_key
    import json

    k = json.dumps(cfg, sort_keys=True)
    with _lock:
        if _engine is None or k != _engine_key:
            name = cfg.get("engine", "kokoro")
            if name not in ENGINES:
                raise ValueError(f"unknown tts engine {name!r} (have: {', '.join(ENGINES)})")
            _engine, _engine_key = ENGINES[name](cfg), k
        return _engine
