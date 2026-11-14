"""Vercel AI Gateway speech models (default: Gemini TTS). Paid per character.

Key: env VERCEL_AI_GATEWAY_KEY or AI_GATEWAY_API_KEY, else the "ai-gateway" secret (or the one named in `key`).
Settings (tts.gateway): key, instructions (speaking style), voices (override the Gemini list), pricePer1k.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request

import numpy as np

from replyline import secrets
from replyline.tts import Engine, wav_samples

URL = "https://ai-gateway.vercel.sh/v4/ai/speech-model"
MODEL = "google/gemini-3.8-flash-tts"
INSTRUCTIONS = "warm, clear, natural pace"
PRICE_PER_1K = 0.016  # USD per 1,000 chars for the default model, measured 2026-11-14
ENV_KEYS = ("VERCEL_AI_GATEWAY_KEY", "AI_GATEWAY_API_KEY")
SECRET = "ai-gateway"

# Gemini TTS prebuilt voices and their published character.
GEMINI = {
    "Achernar": "Soft", "Achird": "Friendly", "Algenib": "Gravelly", "Algieba": "Smooth", "Alnilam": "Firm",
    "Aoede": "Breezy", "Autonoe": "Bright", "Callirrhoe": "Easy-going", "Charon": "Informative", "Despina": "Smooth",
    "Enceladus": "Breathy", "Erinome": "Clear", "Fenrir": "Excitable", "Gacrux": "Mature", "Iapetus": "Clear",
    "Kore": "Firm", "Laomedeia": "Upbeat", "Leda": "Youthful", "Orus": "Firm", "Puck": "Upbeat",
    "Pulcherrima": "Forward", "Rasalgethi": "Informative", "Sadachbia": "Lively", "Sadaltager": "Knowledgeable",
    "Schedar": "Even", "Sulafat": "Warm", "Umbriel": "Easy-going", "Vindemiatrix": "Gentle", "Zephyr": "Bright",
    "Zubenelgenubi": "Casual",
}  # fmt: skip


def gateway_key(secret: str = SECRET) -> str | None:
    for name in ENV_KEYS:
        if os.environ.get(name):
            return os.environ[name]
    return secrets.get(secret)


class Gateway(Engine):
    name = "gateway"
    label = "Gemini · AI Gateway"
    secret = SECRET

    def __init__(self, cfg: dict, voice: str) -> None:
        super().__init__(cfg, voice)
        self._key: tuple[str | None, float] = (None, 0.0)

    def api_key(self) -> str:
        key, at = self._key
        if not key or time.time() - at > 300:  # op:// and cmd: refs are slow; resolve at most every 5 min
            key = gateway_key(self.cfg.get("key") or SECRET)
            self._key = (key, time.time())
        if not key:
            name = self.cfg.get("key") or SECRET
            raise RuntimeError(f"no AI Gateway key ({' or '.join(ENV_KEYS)}, or `replyline` secret {name!r})")
        return key

    def synth(self, sentence: str) -> tuple[np.ndarray, int]:
        key = self.api_key()
        model = self.cfg.get("model") or MODEL
        body = {
            "text": sentence,
            "voice": self.voice,
            "instructions": self.cfg.get("instructions") or INSTRUCTIONS,
            "outputFormat": "wav",
        }
        req = urllib.request.Request(
            URL,
            data=json.dumps(body).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {key}",
                "ai-gateway-protocol-version": "0.0.1",
                "ai-speech-model-specification-version": "4",
                "ai-model-id": model,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                data = json.load(r)
        except urllib.error.HTTPError as e:
            detail = e.read()[:300].decode(errors="replace").replace(key, "***")
            raise RuntimeError(f"AI Gateway {e.code}: {detail}") from None
        except urllib.error.URLError as e:
            raise RuntimeError(f"AI Gateway unreachable: {e.reason}") from None
        cost = ((data.get("providerMetadata") or {}).get("gateway") or {}).get("cost")
        if cost is not None:
            print(f"gateway tts {model} {self.voice}: {len(sentence)} chars, ${cost}", file=sys.stderr, flush=True)
        return wav_samples(base64.b64decode(data["audio"]))

    @classmethod
    def voices(cls, cfg: dict) -> list[dict]:
        if cfg.get("voices"):
            return [{"id": v, "note": ""} for v in cfg["voices"]]
        return [{"id": v, "note": note} for v, note in GEMINI.items()]

    @classmethod
    def key_set(cls, cfg: dict) -> bool:
        return any(os.environ.get(n) for n in ENV_KEYS) or secrets.describe(SECRET)["set"]

    @classmethod
    def price(cls, cfg: dict) -> float | None:
        p = cfg.get("pricePer1k")
        return float(p) if p is not None else (PRICE_PER_1K if (cfg.get("model") or MODEL) == MODEL else None)
