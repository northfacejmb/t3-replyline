from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

from replyline import config, paths


def test_defaults_when_no_file(env: SimpleNamespace) -> None:
    assert config.load() == config.DEFAULTS


def test_user_values_merge_one_level_deep(write_config: Callable[..., Path]) -> None:
    write_config(cache={"yawnMin": 5}, tts={"default": "piper:amy", "kokoro": {"model": "/m.onnx"}})
    cfg = config.load()
    assert cfg["cache"] == {"showAfterMin": "25%", "yawnMin": 5}
    assert cfg["tts"]["default"] == "piper:amy" and cfg["tts"]["favorites"] == ["kokoro:bm_fable"]
    assert cfg["tts"]["kokoro"] == {"speed": 1.2, "model": "/m.onnx"}


def test_corrupt_file_falls_back_to_defaults(env: SimpleNamespace) -> None:
    env.config_dir.mkdir(parents=True)
    (env.config_dir / "config.json").write_text("{not json")
    assert config.load() == config.DEFAULTS


def test_load_returns_a_copy(env: SimpleNamespace) -> None:
    config.load()["cache"]["yawnMin"] = 999
    assert config.DEFAULTS["cache"]["yawnMin"] == "17%"


def test_page_config_hides_server_and_tts(write_config: Callable[..., Path]) -> None:
    write_config(
        tts={"default": "gateway:alloy", "favorites": ["gateway:alloy"], "gateway": {"apiKeyRef": "env:K"}},
        server={"port": 1},
    )
    page = config.page_config()
    assert set(page) == {"context", "cache", "audio", "voices"}
    assert page["voices"] == {"default": "gateway:alloy", "favorites": ["gateway:alloy"]}
    assert "apiKeyRef" not in json.dumps(page) and "port" not in json.dumps(page)


def test_paths_follow_env(env: SimpleNamespace) -> None:
    assert paths.config_dir() == env.config_dir
    assert paths.cache_dir() == env.cache_dir
    assert paths.data_dir() == env.data_dir
    assert paths.t3_db() == env.t3_db
    assert paths.t3_cli() == env.t3_cli


def test_paid_api_keys_are_blank(env: SimpleNamespace) -> None:
    import os

    for var in ("VERCEL_AI_GATEWAY_KEY", "AI_GATEWAY_API_KEY", "OPENAI_API_KEY"):
        assert os.environ[var] == ""
