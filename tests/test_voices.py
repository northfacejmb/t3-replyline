"""Voice ids, catalog, favorites/default, config.update and the voice endpoints (fake engine, no audio libs)."""

from __future__ import annotations

import json
import os
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from typing import ClassVar

import numpy as np
import pytest

from replyline import audio, config, security, server, tts
from replyline.tts import gateway


class Fake(tts.Engine):
    name = "fake"
    label = "Fake"
    calls: ClassVar[list] = []

    def synth(self, sentence: str) -> tuple[np.ndarray, int]:
        Fake.calls.append((self.voice, sentence))
        return np.zeros(100, dtype=np.float32), 8000

    @classmethod
    def voices(cls, cfg: dict) -> list[dict]:
        return [{"id": "alpha", "note": "A"}, {"id": "beta", "note": "B"}]


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch) -> None:
    for name in gateway.ENV_KEYS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("REPLYLINE_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("REPLYLINE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(tts, "ENGINES", {"fake": f"{__name__}:Fake", "gateway": "replyline.tts.gateway:Gateway"})
    monkeypatch.setattr("replyline.secrets._keyring", lambda: None)
    monkeypatch.setattr("replyline.secrets.secrets_file", lambda: tmp_path / "cfg" / "secrets.json")
    tts._engines.clear()
    Fake.calls = []


TTS = {"default": "fake:alpha", "favorites": ["fake:alpha"]}


def test_split_valid_resolve() -> None:
    assert tts.split("gateway:Achird") == ("gateway", "Achird")
    assert tts.valid(TTS, "fake:beta")
    assert not tts.valid(TTS, "fake:gamma")
    assert not tts.valid(TTS, "nope:alpha")
    assert not tts.valid(TTS, "gateway:Achird")  # no key
    assert tts.resolve(TTS, "fake:beta") == "fake:beta"
    assert tts.resolve(TTS, "gateway:Achird") == "fake:alpha"
    assert tts.resolve(TTS, None) == "fake:alpha"
    assert tts.resolve({}, None) == "kokoro:bm_fable"


def test_gateway_valid_with_env_key(monkeypatch) -> None:
    monkeypatch.setenv("VERCEL_AI_GATEWAY_KEY", "gw")
    assert tts.valid(TTS, "gateway:Achird")


def test_catalog() -> None:
    c = tts.catalog(TTS)
    assert c["default"] == "fake:alpha" and c["favorites"] == ["fake:alpha"]
    fake, gw = c["engines"]
    assert fake["name"] == "fake" and fake["voices"][1] == {"id": "fake:beta", "note": "B"}
    assert fake["needsKey"] is False and fake["keySet"] is True and fake["price"] is None
    assert gw["needsKey"] is True and gw["keySet"] is False and gw["price"] == 0.016
    assert "key" not in json.dumps(c).lower().replace("needskey", "").replace("keyset", "")


def test_favorites_patch() -> None:
    p = tts.favorites_patch(TTS, "fake:beta", star=True)
    assert p == {"favorites": ["fake:alpha", "fake:beta"], "default": "fake:alpha"}
    cfg = {**TTS, **p}
    assert tts.favorites_patch(cfg, "fake:beta", make_default=True)["default"] == "fake:beta"
    # unstarring the default is ignored; the default is always a favorite
    assert "fake:alpha" in tts.favorites_patch(cfg, "fake:alpha", star=False)["favorites"]
    assert tts.favorites_patch(cfg, "fake:beta", star=False)["favorites"] == ["fake:alpha"]
    # unstarring a voice whose engine is gone still works
    assert tts.favorites_patch({**cfg, "favorites": ["fake:alpha", "old:x"]}, "old:x", star=False)["favorites"] == [
        "fake:alpha"
    ]
    with pytest.raises(ValueError):
        tts.favorites_patch(TTS, "fake:gamma", star=True)
    with pytest.raises(ValueError):
        tts.favorites_patch(TTS, "gateway:Puck", make_default=True)


def test_job_dir_per_voice() -> None:
    a = tts.engine(TTS, "fake:alpha").key()
    b = tts.engine(TTS, "fake:beta").key()
    assert audio.job_dir("t", "u", a) != audio.job_dir("t", "u", b)


def test_engine_cache_and_key() -> None:
    a1 = tts.engine({**TTS, "fake": {"x": 1}}, "fake:alpha")
    assert tts.engine({**TTS, "fake": {"x": 1}}, "fake:alpha") is a1
    b = tts.engine({**TTS, "fake": {"x": 1}}, "fake:beta")
    assert a1.key() != b.key()
    assert tts.engine({**TTS, "fake": {"x": 2}}, "fake:alpha").key() != a1.key()
    assert tts.engine(TTS).voice == "alpha"


def test_config_defaults_update_and_page_config() -> None:
    cfg = config.load()
    assert cfg["tts"]["default"] == "kokoro:bm_fable" and cfg["tts"]["favorites"] == ["kokoro:bm_fable"]
    config.config_file().parent.mkdir(parents=True)
    config.config_file().write_text(json.dumps({"tts": {"kokoro": {"model": "/m"}}, "cache": {"yawnMin": 5}}))
    cfg = config.load()
    assert cfg["tts"]["kokoro"] == {"speed": 1.2, "model": "/m"}  # nested merge keeps defaults
    assert cfg["cache"] == {"showAfterMin": "25%", "yawnMin": 5}
    new = config.update({"tts": {"favorites": ["a:b"], "default": "a:b"}})
    assert new["tts"]["favorites"] == ["a:b"] and new["tts"]["kokoro"]["model"] == "/m"
    on_disk = json.loads(config.config_file().read_text())
    assert on_disk == {
        "tts": {"kokoro": {"model": "/m"}, "favorites": ["a:b"], "default": "a:b"},
        "cache": {"yawnMin": 5},
    }
    pc = config.page_config()
    assert pc["voices"] == {"favorites": ["a:b"], "default": "a:b"}
    assert "tts" not in pc and "server" not in pc


# --- HTTP endpoints ---------------------------------------------------------------


@pytest.fixture
def srv(tmp_path, monkeypatch):
    config.update({"tts": TTS})
    monkeypatch.setattr(server, "CODES", security.Codes(tmp_path / "codes.jsonl"))
    code = server.codes().code_for("thread-1", "turn-1")

    def encode(samples: np.ndarray, rate: int, out, fmt: str, offset: float = 0.0) -> None:
        out.write_bytes(b"M4A:" + fmt.encode())

    monkeypatch.setattr(audio, "encode", encode)
    audio.CHUNKS.clear()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", code
    httpd.shutdown()


def call(url: str, method: str = "GET", headers: dict | None = None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_voices_json(srv) -> None:
    base, code = srv
    status, body = call(f"{base}/voices.json?c={code}")
    assert status == 200
    d = json.loads(body)
    assert d["default"] == "fake:alpha" and [e["name"] for e in d["engines"]] == ["fake", "gateway"]
    assert call(f"{base}/voices.json")[0] == 403
    assert call(f"{base}/voices.json?c=AAAAAAAAAA")[0] == 403


def test_sample_cached_once(srv, tmp_path) -> None:
    base, code = srv
    s1 = call(f"{base}/sample?c={code}&v=fake:beta")
    s2 = call(f"{base}/sample?c={code}&v=fake:beta")
    assert s1 == s2 == (200, b"M4A:mp4")
    assert Fake.calls == [("beta", tts.SAMPLE_TEXT)]
    files = list((tmp_path / "cache" / audio.SAMPLES).iterdir())
    assert len(files) == 1 and files[0].suffix == ".m4a"
    assert call(f"{base}/sample?c={code}&v=gateway:Puck")[0] == 404  # no key: never synthesized
    assert call(f"{base}/sample?c={code}&v=fake:gamma")[0] == 404
    assert call(f"{base}/sample?v=fake:beta")[0] == 403


def test_voice_settings(srv) -> None:
    base, code = srv
    h = {"X-Replyline": "1"}
    assert call(f"{base}/voice-settings?c={code}&v=fake:beta&star=1", "POST")[0] == 403  # header required
    assert call(f"{base}/voice-settings?v=fake:beta&star=1", "POST", h)[0] == 403  # code required
    status, body = call(f"{base}/voice-settings?c={code}&v=fake:beta&star=1", "POST", h)
    assert status == 200 and json.loads(body)["favorites"] == ["fake:alpha", "fake:beta"]
    status, body = call(f"{base}/voice-settings?c={code}&v=fake:beta&default=1", "POST", h)
    assert json.loads(body)["default"] == "fake:beta"
    assert config.load()["tts"]["default"] == "fake:beta"
    assert call(f"{base}/voice-settings?c={code}&v=fake:gamma&star=1", "POST", h)[0] == 400
    status, _ = call(f"{base}/voice-settings?c={code}", "OPTIONS")
    assert status == 204


def test_purge_keeps_samples(tmp_path, monkeypatch) -> None:
    cache = tmp_path / "cache"
    (cache / audio.SAMPLES).mkdir(parents=True)
    (cache / "oldjob").mkdir()
    for d in (cache / audio.SAMPLES, cache / "oldjob"):
        os.utime(d, (0, 0))

    def stop(_: float) -> None:
        raise StopIteration

    monkeypatch.setattr(audio.time, "sleep", stop)
    with pytest.raises(StopIteration):
        audio.purge_loop({security.CODES_NAME, audio.SAMPLES})
    assert (cache / audio.SAMPLES).exists() and not (cache / "oldjob").exists()
