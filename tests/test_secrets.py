"""replyline.secrets: keychain (mocked) -> 0600 file fallback, references, masking."""

from __future__ import annotations

import json
import stat

import pytest

from replyline import secrets


class FakeKeyring:
    def __init__(self, broken: bool = False) -> None:
        self.store: dict[tuple[str, str], str] = {}
        self.broken = broken

    def get_password(self, service: str, name: str) -> str | None:
        if self.broken:
            raise RuntimeError("no backend")
        return self.store.get((service, name))

    def set_password(self, service: str, name: str, value: str) -> None:
        if self.broken:
            raise RuntimeError("no backend")
        self.store[(service, name)] = value

    def delete_password(self, service: str, name: str) -> None:
        self.store.pop((service, name), None)


@pytest.fixture
def kr(tmp_path, monkeypatch) -> FakeKeyring:
    monkeypatch.setenv("REPLYLINE_CONFIG_DIR", str(tmp_path))
    fake = FakeKeyring()
    monkeypatch.setattr(secrets, "_keyring", lambda: fake)
    return fake


def test_keychain_first(kr: FakeKeyring) -> None:
    assert secrets.set_value("ai-gateway", "sk-abcdefghijkl1234") == "keychain"
    assert kr.store[("replyline", "ai-gateway")] == "sk-abcdefghijkl1234"
    assert secrets.get("ai-gateway") == "sk-abcdefghijkl1234"
    assert not secrets.secrets_file().exists()
    d = secrets.describe("ai-gateway")
    assert d == {"set": True, "store": "keychain", "ref": None, "masked": "sk-…1234"}


def test_file_fallback_is_0600(kr: FakeKeyring) -> None:
    kr.broken = True
    assert secrets.set_value("openai", "sk-zzzzzzzzzzzz9876") == "file"
    f = secrets.secrets_file()
    assert stat.S_IMODE(f.stat().st_mode) == 0o600
    assert json.loads(f.read_text()) == {"openai": "sk-zzzzzzzzzzzz9876"}
    assert secrets.get("openai") == "sk-zzzzzzzzzzzz9876"
    assert secrets.describe("openai")["store"] == "file"
    secrets.delete("openai")
    assert secrets.get("openai") is None
    assert secrets.describe("openai") == {"set": False, "store": None, "ref": None, "masked": None}


def test_moving_to_keychain_clears_file(kr: FakeKeyring) -> None:
    kr.broken = True
    secrets.set_value("x", "literal-key-0001")
    kr.broken = False
    secrets.set_value("x", "literal-key-0002")
    assert "x" not in json.loads(secrets.secrets_file().read_text())
    assert secrets.get("x") == "literal-key-0002"


def test_env_ref(kr: FakeKeyring, monkeypatch) -> None:
    monkeypatch.setenv("MY_TTS_KEY", "from-env")
    secrets.set_ref("k", "env:MY_TTS_KEY")
    assert secrets.get("k") == "from-env"
    d = secrets.describe("k")
    assert d["ref"] == "env:MY_TTS_KEY" and d["masked"] is None
    monkeypatch.delenv("MY_TTS_KEY")
    assert secrets.get("k") is None


def test_cmd_ref(kr: FakeKeyring) -> None:
    secrets.set_ref("k", "cmd:printf ' from-cmd \\n'")
    assert secrets.get("k") == "from-cmd"
    secrets.set_ref("k", "cmd:exit 3")
    assert secrets.get("k") is None


def test_op_ref(kr: FakeKeyring, monkeypatch) -> None:
    calls = []

    class R:
        returncode, stdout = 0, "op-secret\n"

    def run(args, **kw):
        calls.append(args)
        return R()

    monkeypatch.setattr(secrets.subprocess, "run", run)
    secrets.set_ref("k", "op://Employee/replyline/key")
    assert secrets.get("k") == "op-secret"
    assert calls == [["op", "read", "op://Employee/replyline/key"]]


def test_validation(kr: FakeKeyring) -> None:
    with pytest.raises(ValueError):
        secrets.set_value("k", "env:FOO")
    with pytest.raises(ValueError):
        secrets.set_value("k", "  ")
    with pytest.raises(ValueError):
        secrets.set_ref("k", "plain-key")
    assert secrets.get("missing") is None


def test_mask_short() -> None:
    assert secrets.mask("abc123") == "…23"
