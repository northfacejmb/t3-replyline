"""Any OpenAI-compatible `/v1/audio/speech` endpoint (OpenAI, local servers, …).

Settings (tts.openai): baseUrl (e.g. https://api.openai.com/v1), model, voices (list),
key (secret name; omit for servers without auth), instructions, speed.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

import numpy as np

from replyline import secrets
from replyline.tts import Engine, wav_samples


def speech_url(base: str) -> str:
    base = base.rstrip("/")
    return base + ("/audio/speech" if base.endswith("/v1") else "/v1/audio/speech")


class OpenAI(Engine):
    name = "openai"
    label = "OpenAI-compatible"

    def synth(self, sentence: str) -> tuple[np.ndarray, int]:
        headers = {"Content-Type": "application/json"}
        key = secrets.get(self.cfg["key"]) if self.cfg.get("key") else None
        if self.cfg.get("key") and not key:
            raise RuntimeError(f"no key in secret {self.cfg['key']!r}")
        if key:
            headers["Authorization"] = f"Bearer {key}"
        body = {"model": self.cfg["model"], "input": sentence, "voice": self.voice, "response_format": "wav"}
        for k in ("instructions", "speed"):
            if self.cfg.get(k):
                body[k] = self.cfg[k]
        req = urllib.request.Request(speech_url(self.cfg["baseUrl"]), data=json.dumps(body).encode(), headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return wav_samples(r.read())
        except urllib.error.HTTPError as e:
            detail = e.read()[:300].decode(errors="replace")
            raise RuntimeError(f"speech API {e.code}: {detail.replace(key, '***') if key else detail}") from None
        except urllib.error.URLError as e:
            raise RuntimeError(f"speech API unreachable: {e.reason}") from None

    @classmethod
    def available(cls, cfg: dict) -> bool:
        return bool(cfg.get("baseUrl") and cfg.get("model") and cfg.get("voices"))

    @classmethod
    def key_set(cls, cfg: dict) -> bool:
        return not cfg.get("key") or secrets.describe(cfg["key"])["set"]

    @classmethod
    def price(cls, cfg: dict) -> float | None:
        return float(cfg["pricePer1k"]) if cfg.get("pricePer1k") is not None else None
