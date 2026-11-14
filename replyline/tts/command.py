"""Any local command: sentence on stdin -> WAV on stdout.

Settings (tts.command): cmd (argument list; "{voice}" is replaced), voices (list, default ["default"]).
The voice is also in env REPLYLINE_VOICE.
"""

from __future__ import annotations

import os
import shlex
import subprocess

import numpy as np

from replyline.tts import Engine, wav_samples


class Command(Engine):
    name = "command"
    label = "Command"

    def synth(self, sentence: str) -> tuple[np.ndarray, int]:
        cmd = self.cfg["cmd"]
        args = shlex.split(cmd) if isinstance(cmd, str) else list(cmd)
        args = [a.replace("{voice}", self.voice) for a in args]
        r = subprocess.run(
            args,
            input=sentence.encode(),
            capture_output=True,
            timeout=120,
            env={**os.environ, "REPLYLINE_VOICE": self.voice},
            check=False,
        )
        if r.returncode != 0:
            raise RuntimeError(f"tts command exited {r.returncode}: {r.stderr[:300].decode(errors='replace')}")
        return wav_samples(r.stdout)

    @classmethod
    def available(cls, cfg: dict) -> bool:
        return bool(cfg.get("cmd"))

    @classmethod
    def voices(cls, cfg: dict) -> list[dict]:
        return [{"id": v, "note": ""} for v in cfg.get("voices") or ["default"]]
