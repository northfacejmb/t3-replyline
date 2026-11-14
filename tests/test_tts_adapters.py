"""TTS adapters with fakes: no network, no paid calls, no real models."""

from __future__ import annotations

import base64
import io
import json
import sys
import types
import urllib.error

import numpy as np
import pytest
import soundfile as sf

from replyline import secrets, tts
from replyline.tts import command, gateway, kokoro, openai, piper, say


def wav(n: int = 2400, rate: int = 24000, channels: int = 1) -> bytes:
    buf = io.BytesIO()
    sf.write(buf, np.full((n, channels), 0.25, dtype=np.float32), rate, format="WAV")
    return buf.getvalue()


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch) -> dict:
    """Temp dirs, no gateway key in env, keychain replaced by a dict."""
    for name in gateway.ENV_KEYS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("REPLYLINE_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("REPLYLINE_DATA_DIR", str(tmp_path / "data"))
    store: dict = {}
    fake = types.SimpleNamespace(
        get_password=lambda s, n: store.get(n),
        set_password=lambda s, n, v: store.__setitem__(n, v),
        delete_password=lambda s, n: store.pop(n, None),
    )
    monkeypatch.setattr(secrets, "_keyring", lambda: fake)
    tts._engines.clear()
    return store


class Resp(io.BytesIO):
    def __enter__(self) -> Resp:  # noqa: PYI034
        return self

    def __exit__(self, *a: object) -> None:
        pass


class Calls(list):
    reply: bytes | Exception = b""


@pytest.fixture
def urlopen(monkeypatch) -> Calls:
    """Captures requests; the test sets urlopen.reply to the bytes (or exception) to return."""
    calls = Calls()

    def fake(req, timeout=None):
        calls.append(req)
        r = calls.reply
        if isinstance(r, Exception):
            raise r
        return Resp(r)

    monkeypatch.setattr("urllib.request.urlopen", fake)
    return calls


# --- Vercel AI Gateway ---------------------------------------------------------


def test_gateway_request_and_cost_log(urlopen, monkeypatch, capsys) -> None:
    monkeypatch.setenv("AI_GATEWAY_API_KEY", "gw-test-key")
    urlopen.reply = json.dumps(
        {"audio": base64.b64encode(wav(channels=2)).decode(), "providerMetadata": {"gateway": {"cost": "0.0001"}}}
    ).encode()
    e = gateway.Gateway({"instructions": "calm"}, "Achird")
    samples, rate = e.synth("Hello there.")
    assert rate == 24000 and samples.ndim == 1 and samples.dtype == np.float32 and len(samples) == 2400
    req = urlopen[0]
    assert req.full_url == gateway.URL
    h = {k.lower(): v for k, v in req.header_items()}
    assert h["authorization"] == "Bearer gw-test-key"
    assert h["ai-model-id"] == "google/gemini-3.8-flash-tts"
    assert h["ai-gateway-protocol-version"] == "0.0.1" and h["ai-speech-model-specification-version"] == "4"
    assert json.loads(req.data) == {
        "text": "Hello there.",
        "voice": "Achird",
        "instructions": "calm",
        "outputFormat": "wav",
    }
    err = capsys.readouterr().err
    assert "$0.0001" in err and "gw-test-key" not in err


def test_gateway_key_from_secrets(urlopen, isolated) -> None:
    assert not gateway.Gateway.key_set({})
    secrets.set_value("ai-gateway", "gw-secret-key-123")
    assert gateway.Gateway.key_set({})
    urlopen.reply = json.dumps({"audio": base64.b64encode(wav()).decode()}).encode()
    gateway.Gateway({}, "Puck").synth("Hi.")
    assert dict(urlopen[0].header_items())["Authorization"] == "Bearer gw-secret-key-123"


def test_gateway_no_key(urlopen) -> None:
    with pytest.raises(RuntimeError, match="no AI Gateway key"):
        gateway.Gateway({}, "Puck").synth("Hi.")
    assert urlopen == []


def test_gateway_http_error_hides_key(urlopen, monkeypatch) -> None:
    monkeypatch.setenv("VERCEL_AI_GATEWAY_KEY", "gw-leaky")
    urlopen.reply = urllib.error.HTTPError(gateway.URL, 401, "no", {}, io.BytesIO(b"bad key gw-leaky"))
    with pytest.raises(RuntimeError) as e:
        gateway.Gateway({}, "Puck").synth("Hi.")
    assert "401" in str(e.value) and "gw-leaky" not in str(e.value)


def test_gateway_voices_and_price() -> None:
    ids = [v["id"] for v in gateway.Gateway.voices({})]
    assert len(ids) == 30 and {"Achird", "Orus", "Puck", "Sulafat"} <= set(ids)
    assert gateway.Gateway.voices({"voices": ["alloy"]}) == [{"id": "alloy", "note": ""}]
    assert gateway.Gateway.price({}) == 0.016
    assert gateway.Gateway.price({"model": "other/model"}) is None
    assert gateway.Gateway.price({"model": "other/model", "pricePer1k": 0.03}) == 0.03


# --- OpenAI-compatible -----------------------------------------------------------


def test_openai_request(urlopen, isolated) -> None:
    secrets.set_value("openai", "sk-openai-test-1")
    urlopen.reply = wav(rate=22050)
    cfg = {
        "baseUrl": "https://api.example.com/v1/",
        "model": "tts-1",
        "voices": ["alloy"],
        "key": "openai",
        "speed": 1.1,
    }
    samples, rate = openai.OpenAI(cfg, "alloy").synth("Hi.")
    assert rate == 22050 and len(samples) == 2400
    req = urlopen[0]
    assert req.full_url == "https://api.example.com/v1/audio/speech"
    assert dict(req.header_items())["Authorization"] == "Bearer sk-openai-test-1"
    body = json.loads(req.data)
    assert body == {"model": "tts-1", "input": "Hi.", "voice": "alloy", "response_format": "wav", "speed": 1.1}


def test_openai_without_auth(urlopen) -> None:
    urlopen.reply = wav()
    openai.OpenAI({"baseUrl": "http://localhost:8880", "model": "kokoro"}, "af_heart").synth("Hi.")
    assert urlopen[0].full_url == "http://localhost:8880/v1/audio/speech"
    assert "Authorization" not in dict(urlopen[0].header_items())


def test_openai_missing_key(urlopen) -> None:
    with pytest.raises(RuntimeError, match="no key"):
        openai.OpenAI({"baseUrl": "x", "model": "m", "key": "openai"}, "v").synth("Hi.")
    assert not openai.OpenAI.key_set({"key": "openai"})
    assert openai.OpenAI.key_set({})


def test_openai_available() -> None:
    assert not openai.OpenAI.available({})
    assert openai.OpenAI.available({"baseUrl": "x", "model": "m", "voices": ["a"]})


# --- Command -----------------------------------------------------------------------


def test_command(tmp_path) -> None:
    out = tmp_path / "out.wav"
    out.write_bytes(wav(rate=16000))
    script = tmp_path / "fake.py"
    script.write_text(
        "import os,sys\n"
        f"open({str(tmp_path / 'seen')!r},'w').write(sys.argv[1]+'|'+os.environ['REPLYLINE_VOICE']+'|'+sys.stdin.read())\n"
        f"sys.stdout.buffer.write(open({str(out)!r},'rb').read())\n"
    )
    cfg = {"cmd": [sys.executable, str(script), "--voice={voice}"]}
    samples, rate = command.Command(cfg, "amy").synth("Hello.")
    assert rate == 16000 and len(samples) == 2400
    assert (tmp_path / "seen").read_text() == "--voice=amy|amy|Hello."
    assert command.Command.voices({}) == [{"id": "default", "note": ""}]


def test_command_failure() -> None:
    with pytest.raises(RuntimeError, match="exited 3"):
        command.Command({"cmd": f"{sys.executable} -c 'import sys; sys.exit(3)'"}, "x").synth("Hi.")


# --- macOS say ---------------------------------------------------------------------


def test_say(monkeypatch) -> None:
    seen = {}

    def run(args, **kw):
        if args[:3] == ["say", "-v", "?"]:
            return types.SimpleNamespace(
                stdout="Daniel              en_GB    # Hello! My name is Daniel.\n"
                "Eddy (English (UK)) en_GB    # Hello! My name is Eddy.\n"
                "Alice               it_IT    # Ciao! Mi chiamo Alice.\n"
            )
        seen["args"], seen["input"] = args, kw["input"]
        out = args[args.index("-o") + 1]
        sf.write(out, np.zeros(1000, dtype=np.float32), 22050, format="AIFF")
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(say.subprocess, "run", run)
    say.all_voices.cache_clear()
    try:
        assert [v["id"] for v in say.Say.voices({})] == ["Daniel", "Eddy (English (UK))"]
        assert [v["id"] for v in say.Say.voices({"langs": ["it"]})] == ["Alice"]
        samples, rate = say.Say({"rate": 200}, "Daniel").synth("-dash first")
        assert rate == 22050 and len(samples) == 1000
        assert seen["args"][:3] == ["say", "-v", "Daniel"] and seen["args"][-2:] == ["-r", "200"]
        assert seen["input"] == "-dash first"  # text goes on stdin, never as an argument
    finally:
        say.all_voices.cache_clear()


# --- Piper -------------------------------------------------------------------------


def test_piper_new_api(tmp_path, monkeypatch) -> None:
    (tmp_path / "en_US-amy-medium.onnx").write_bytes(b"")
    chunk = types.SimpleNamespace(audio_float_array=np.ones(500, dtype=np.float32), sample_rate=22050)
    voice = types.SimpleNamespace(
        synthesize=lambda text: iter([chunk, chunk]), config=types.SimpleNamespace(sample_rate=22050)
    )
    loaded = []
    fake = types.ModuleType("piper")
    fake.PiperVoice = types.SimpleNamespace(load=lambda p: loaded.append(p) or voice)
    monkeypatch.setitem(sys.modules, "piper", fake)
    piper._models.clear()
    cfg = {"dir": str(tmp_path)}
    assert piper.Piper.voices(cfg) == [{"id": "en_US-amy-medium", "note": ""}]
    samples, rate = piper.Piper(cfg, "en_US-amy-medium").synth("Hi.")
    assert rate == 22050 and len(samples) == 1000
    assert loaded == [str(tmp_path / "en_US-amy-medium.onnx")]


def test_piper_old_api(tmp_path, monkeypatch) -> None:
    pcm = (np.full(300, 16384, dtype=np.int16)).tobytes()
    voice = types.SimpleNamespace(
        synthesize_stream_raw=lambda text: iter([pcm]), config=types.SimpleNamespace(sample_rate=16000)
    )
    fake = types.ModuleType("piper")
    fake.PiperVoice = types.SimpleNamespace(load=lambda p: voice)
    monkeypatch.setitem(sys.modules, "piper", fake)
    piper._models.clear()
    samples, rate = piper.Piper({"dir": str(tmp_path)}, "x").synth("Hi.")
    assert rate == 16000 and np.allclose(samples, 0.5)


def test_piper_unavailable_without_voices(tmp_path) -> None:
    assert not piper.Piper.available({"dir": str(tmp_path / "none")})


# --- Kokoro (voices file only; the model is never loaded here) ----------------------


def test_kokoro_voices(tmp_path) -> None:
    vf = tmp_path / "voices.bin"
    with vf.open("wb") as f:
        np.savez(f, bm_fable=np.zeros(1), af_heart=np.zeros(1))
    model = tmp_path / "m.onnx"
    cfg = {"model": str(model), "voices": str(vf)}
    assert not kokoro.Kokoro.available(cfg)
    model.write_bytes(b"")
    assert kokoro.Kokoro.available(cfg)
    assert kokoro.Kokoro.voices(cfg) == [
        {"id": "af_heart", "label": "Heart", "note": "US · female"},
        {"id": "bm_fable", "label": "Fable", "note": "UK · male"},
    ]


# --- tts.test (agent B's CLI calls this) --------------------------------------------


def test_test_ok_and_errors(urlopen, monkeypatch) -> None:
    urlopen.reply = wav()
    ok = tts.test({"engine": "openai", "baseUrl": "http://localhost:1", "model": "m", "voices": ["v"]})
    assert ok == {"ok": True, "error": None}
    assert json.loads(urlopen[0].data)["voice"] == "v"
    assert tts.test({"engine": "openai"})["ok"] is False
    assert "unknown tts engine" in tts.test({"engine": "nope"})["error"]
    r = tts.test({"engine": "gateway"})
    assert r["ok"] is False and "no AI Gateway key" in r["error"]
