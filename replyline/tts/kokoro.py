"""Kokoro (local ONNX). Default engine. Models in ~/.local/share/replyline unless `model`/`voices` are set."""

from __future__ import annotations

import threading
from pathlib import Path

import numpy as np

from replyline import paths
from replyline.tts import Engine

MODEL = "kokoro-v1.0.onnx"
VOICES = "voices-v1.0.bin"
LANGS = {"a": "US", "b": "UK", "e": "Spanish", "f": "French", "h": "Hindi", "i": "Italian"}
LANGS |= {"j": "Japanese", "p": "Portuguese", "z": "Chinese"}
_models: dict[tuple[str, str], object] = {}
_load = threading.Lock()


def files(cfg: dict) -> tuple[Path, Path]:
    d = paths.data_dir()
    return (
        Path(cfg.get("model") or d / MODEL).expanduser(),
        Path(cfg.get("voices") or d / VOICES).expanduser(),
    )


class Kokoro(Engine):
    name = "kokoro"
    label = "Kokoro"

    def files(self) -> tuple[Path, Path]:
        return files(self.cfg)

    def model(self) -> object:  # kokoro_onnx.Kokoro, imported lazily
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
            voice=self.voice or "bm_fable",
            speed=float(self.cfg.get("speed") or 1.0),
            lang=self.cfg.get("lang") or "en-us",
        )
        return np.asarray(samples, dtype=np.float32), int(rate)

    @classmethod
    def available(cls, cfg: dict) -> bool:
        return all(f.exists() for f in files(cfg))

    @classmethod
    def voices(cls, cfg: dict) -> list[dict]:
        with np.load(files(cfg)[1]) as npz:  # reads only the zip index
            names = sorted(npz.files)
        out = []
        for n in names:
            lang = LANGS.get(n[:1], "")
            sex = {"f": "female", "m": "male"}.get(n[1:2], "")
            out.append(
                {"id": n, "label": n[3:].replace("_", " ").title(), "note": " · ".join(x for x in (lang, sex) if x)}
            )
        return out
