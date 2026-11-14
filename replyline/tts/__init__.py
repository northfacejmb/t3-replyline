"""Text-to-speech adapters.

Every engine turns ONE sentence into (samples, rate): a 1-D float32 numpy array in
[-1, 1] and its sample rate. A voice id is "<engine>:<voice>", e.g. "kokoro:bm_fable".
Engine settings live in the config under `tts.<engine>`; `tts.default` and
`tts.favorites` are voice ids.

To add an engine: subclass Engine in a new module (voices(), available(), synth()),
register it in ENGINES, add tests/test_tts_<name>.py with fakes (no network).
"""

from __future__ import annotations

import importlib
import io
import json
import threading

import numpy as np

SAMPLE_TEXT = "Hi! This is how I sound reading your replies."


class Engine:
    name = "base"
    label = "Base"
    secret: str | None = None  # name in replyline.secrets when the engine needs a key

    def __init__(self, cfg: dict, voice: str) -> None:
        self.cfg = cfg  # this engine's settings (tts.<name>)
        self.voice = voice

    def key(self) -> str:
        """Everything that changes the audio for the same sentence (cache key)."""
        return f"{self.name}|{self.voice}|{json.dumps(self.cfg, sort_keys=True)}"

    def warm(self) -> None:
        """Load models ahead of the first request (optional)."""

    def synth(self, sentence: str) -> tuple[np.ndarray, int]:
        raise NotImplementedError

    @classmethod
    def available(cls, cfg: dict) -> bool:
        """Installed and configured (a missing key does not count here)."""
        return True

    @classmethod
    def voices(cls, cfg: dict) -> list[dict]:
        """[{"id": voice name, "note": short description}]."""
        return [{"id": v, "note": ""} for v in cfg.get("voices") or []]

    @classmethod
    def key_set(cls, cfg: dict) -> bool:
        name = cfg.get("key") or cls.secret  # tts.<engine>.key overrides the secret name
        if not name:
            return True
        from replyline import secrets

        return secrets.describe(name)["set"]

    @classmethod
    def price(cls, cfg: dict) -> float | None:
        """USD per 1,000 characters, for paid engines."""
        return None


def wav_samples(data: bytes) -> tuple[np.ndarray, int]:
    """WAV/AIFF bytes -> mono float32 samples, rate."""
    import soundfile as sf

    samples, rate = sf.read(io.BytesIO(data), dtype="float32", always_2d=True)
    return samples.mean(axis=1).astype(np.float32), int(rate)


ENGINES: dict[str, str] = {
    "kokoro": "replyline.tts.kokoro:Kokoro",
    "gateway": "replyline.tts.gateway:Gateway",
    "piper": "replyline.tts.piper:Piper",
    "say": "replyline.tts.say:Say",
    "openai": "replyline.tts.openai:OpenAI",
    "command": "replyline.tts.command:Command",
}
DEFAULT_VOICE = "kokoro:bm_fable"


def engine_class(name: str) -> type[Engine]:
    if name not in ENGINES:
        raise ValueError(f"unknown tts engine {name!r} (have: {', '.join(ENGINES)})")
    mod, _, cls = ENGINES[name].partition(":")
    return getattr(importlib.import_module(mod), cls)


def split(voice_id: str) -> tuple[str, str]:
    engine_name, _, voice = (voice_id or "").partition(":")
    return engine_name, voice


def settings(tts_cfg: dict, name: str) -> dict:
    s = tts_cfg.get(name)
    return s if isinstance(s, dict) else {}


def usable(tts_cfg: dict, name: str) -> bool:
    """Installed, configured and (if needed) has a key."""
    try:
        cls = engine_class(name)
        s = settings(tts_cfg, name)
        return cls.available(s) and cls.key_set(s)
    except Exception:  # noqa: BLE001 — a broken adapter must not break the rest
        return False


def valid(tts_cfg: dict, voice_id: str | None) -> bool:
    name, voice = split(voice_id or "")
    if not voice or name not in ENGINES or not usable(tts_cfg, name):
        return False
    try:
        return any(v["id"] == voice for v in engine_class(name).voices(settings(tts_cfg, name)))
    except Exception:  # noqa: BLE001
        return False


def default_voice(tts_cfg: dict) -> str:
    return tts_cfg.get("default") or DEFAULT_VOICE


def resolve(tts_cfg: dict, voice_id: str | None) -> str:
    """The requested voice when it is usable, else the default."""
    default = default_voice(tts_cfg)
    return voice_id if voice_id and voice_id != default and valid(tts_cfg, voice_id) else default


def favorites_patch(tts_cfg: dict, voice_id: str, star: bool | None = None, make_default: bool = False) -> dict:
    """The `tts` config patch to star/unstar a voice and/or make it the default.

    The default is always a favorite: making a voice default stars it, and unstarring the default is ignored.
    Raises ValueError when starring or defaulting a voice that is not usable.
    """
    if (star or make_default) and not valid(tts_cfg, voice_id):
        raise ValueError("unknown voice")
    default = voice_id if make_default else default_voice(tts_cfg)
    favs = list(tts_cfg.get("favorites") or [])
    if (star or make_default) and voice_id not in favs:
        favs.append(voice_id)
    if star is False and voice_id != default:
        favs = [f for f in favs if f != voice_id]
    if default not in favs:
        favs.insert(0, default)
    return {"favorites": favs, "default": default}


def catalog(tts_cfg: dict) -> dict:
    """Everything the voice picker shows. Never includes key values."""
    engines = []
    for name in ENGINES:
        try:
            cls = engine_class(name)
            s = settings(tts_cfg, name)
            if not cls.available(s):
                continue
            engines.append(
                {
                    "name": name,
                    "label": cls.label,
                    "needsKey": bool(cls.secret),
                    "keySet": cls.key_set(s),
                    "price": cls.price(s),
                    "voices": [{**v, "id": f"{name}:{v['id']}"} for v in cls.voices(s)],
                }
            )
        except Exception as e:  # noqa: BLE001 — one broken adapter must not hide the others
            print(f"tts {name}: {e}", flush=True)
    return {"engines": engines, "favorites": list(tts_cfg.get("favorites") or []), "default": default_voice(tts_cfg)}


_engines: dict[str, Engine] = {}
_lock = threading.Lock()


def engine(tts_cfg: dict, voice_id: str | None = None) -> Engine:
    """The engine for a voice id (default voice when None); rebuilt only when its settings change."""
    voice_id = voice_id or default_voice(tts_cfg)
    name, voice = split(voice_id)
    s = settings(tts_cfg, name)
    k = voice_id + "|" + json.dumps(s, sort_keys=True)
    with _lock:
        if k not in _engines:
            _engines[k] = engine_class(name)(s, voice)
        return _engines[k]


def test(engine_cfg: dict) -> dict:
    """Synthesize one short line. engine_cfg = {"engine": name, "voice": optional, **settings}.

    Paid engines spend a fraction of a cent. Returns {"ok": bool, "error": str | None}.
    """
    cfg = dict(engine_cfg)
    name = cfg.pop("engine", "kokoro")
    voice = cfg.pop("voice", None)
    try:
        cls = engine_class(name)
        if not cls.available(cfg):
            return {"ok": False, "error": f"{name} is not installed or configured"}
        voice = voice or next(iter(v["id"] for v in cls.voices(cfg)), "")
        samples, rate = cls(cfg, voice).synth("Test.")
        if len(samples) == 0 or rate <= 0:
            return {"ok": False, "error": "no audio returned"}
        return {"ok": True, "error": None}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:300]}
