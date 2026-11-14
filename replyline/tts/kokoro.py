"""Kokoro (local ONNX). Default engine. Models in ~/.local/share/replyline unless `model`/`voices` are set."""

from __future__ import annotations

import threading
from pathlib import Path

import numpy as np

from replyline import paths
from replyline.tts import Engine

MODEL = "kokoro-v1.0.onnx"
VOICES = "voices-v1.0.bin"
_models: dict[tuple[str, str], object] = {}
_load = threading.Lock()


class Kokoro(Engine):
    name = "kokoro"

    def files(self) -> tuple[Path, Path]:
        d = paths.data_dir()
        return (
            Path(self.cfg.get("model") or d / MODEL).expanduser(),
            Path(self.cfg.get("voices") or d / VOICES).expanduser(),
        )

    def model(self):
        model, voices = self.files()
        with _load:
            k = (str(model), str(voices))
            if k not in _models:
                from kokoro_onnx import Kokoro as K

                _models[k] = K(str(model), str(voices))
            return _models[k]

    def warm(self) -> None:
        self.model()

    def synth(self, sentence: str) -> tuple[np.ndarray, int]:
        samples, rate = self.model().create(
            sentence,
            voice=self.cfg.get("voice") or "bm_fable",
            speed=float(self.cfg.get("speed") or 1.0),
            lang=self.cfg.get("lang") or "en-us",
        )
        return np.asarray(samples, dtype=np.float32), int(rate)
