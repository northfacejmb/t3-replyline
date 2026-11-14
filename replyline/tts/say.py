"""macOS `say`. Settings (tts.say): rate (words per minute), langs (voice language prefixes, default ["en"])."""

from __future__ import annotations

import functools
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

from replyline.tts import Engine, wav_samples

LINE = re.compile(r"^(.*\S)\s+([a-z]{2,3}_[A-Za-z0-9]+)\s+#")


@functools.cache
def all_voices() -> tuple[tuple[str, str], ...]:
    """(name, locale) for every installed voice."""
    out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=10, check=False).stdout
    return tuple((m[1], m[2]) for m in map(LINE.match, out.splitlines()) if m)


class Say(Engine):
    name = "say"
    label = "macOS"

    def synth(self, sentence: str) -> tuple[np.ndarray, int]:
        with tempfile.TemporaryDirectory(prefix="replyline-say-") as d:
            out = Path(d) / "s.aiff"
            args = ["say", "-v", self.voice, "-o", str(out), "-f", "-"]
            if self.cfg.get("rate"):
                args += ["-r", str(int(self.cfg["rate"]))]
            subprocess.run(args, input=sentence, text=True, capture_output=True, timeout=60, check=True)
            return wav_samples(out.read_bytes())

    @classmethod
    def available(cls, cfg: dict) -> bool:
        return sys.platform == "darwin" and shutil.which("say") is not None

    @classmethod
    def voices(cls, cfg: dict) -> list[dict]:
        langs = tuple(cfg.get("langs") or ["en"])
        return [{"id": n, "note": loc.replace("_", " ")} for n, loc in all_voices() if loc.startswith(langs)]
