"""Piper (local ONNX, optional dependency `piper-tts`). Voices: <dir>/*.onnx (default ~/.local/share/replyline/piper)."""

from __future__ import annotations

import importlib.util
import threading
from pathlib import Path

import numpy as np

from replyline import paths
from replyline.tts import Engine

_models: dict[str, object] = {}
_load = threading.Lock()


def voice_dir(cfg: dict) -> Path:
    return Path(cfg.get("dir") or paths.data_dir() / "piper").expanduser()


class Piper(Engine):
    name = "piper"
    label = "Piper"

    def model(self) -> object:  # piper.PiperVoice, imported lazily
        path = str(voice_dir(self.cfg) / f"{self.voice}.onnx")
        with _load:
            if path not in _models:
                from piper import PiperVoice

                _models[path] = PiperVoice.load(path)
            return _models[path]

    def warm(self) -> None:
        self.model()

    def synth(self, sentence: str) -> tuple[np.ndarray, int]:
        v = self.model()
        if hasattr(v, "synthesize_stream_raw"):  # piper-tts 1.2: 16-bit PCM bytes
            pcm = b"".join(v.synthesize_stream_raw(sentence))
            return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768, int(v.config.sample_rate)
        chunks = list(v.synthesize(sentence))  # piper-tts 1.3+: AudioChunk objects
        if not chunks:
            return np.zeros(0, dtype=np.float32), int(v.config.sample_rate)
        return np.concatenate([c.audio_float_array for c in chunks]).astype(np.float32), int(chunks[0].sample_rate)

    @classmethod
    def available(cls, cfg: dict) -> bool:
        return importlib.util.find_spec("piper") is not None and bool(cls.voices(cfg))

    @classmethod
    def voices(cls, cfg: dict) -> list[dict]:
        d = voice_dir(cfg)
        return [{"id": f.stem, "note": ""} for f in sorted(d.glob("*.onnx"))] if d.is_dir() else []
