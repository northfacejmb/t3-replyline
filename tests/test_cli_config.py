"""`replyline config get|set|unset|import|push` and the SSH commands they build."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from replyline import cli
from replyline.setup import configedit, remote
from tests.setup_fakes import FakeRunner, home_fixture  # noqa: F401


def user_cfg(home: Path) -> dict:
    return json.loads((home / ".config" / "replyline" / "config.json").read_text())


def test_dotted_get_set_unset() -> None:
    d: dict = {}
    configedit.set_(d, "context.yellow", 200000)
    configedit.set_(d, "context.red", 250000)
    assert configedit.get(d, "context.yellow") == 200000
    configedit.unset(d, "context.red")
    assert d == {"context": {"yellow": 200000}}
    with pytest.raises(KeyError):
        configedit.get(d, "context.red")


@pytest.mark.parametrize(
    ("raw", "value"), [("12", 12), ("true", True), ('["phone"]', ["phone"]), ("bm_fable", "bm_fable")]
)
def test_parse_value(raw: str, value: object) -> None:
    assert configedit.parse_value(raw) == value


def test_set_then_get(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["config", "set", "context.yellow", "200000"], FakeRunner()) == 0
    assert cli.main(["config", "set", "show.on", '["phone","desktop"]'], FakeRunner()) == 0
    assert user_cfg(home) == {"context": {"yellow": 200000}, "show": {"on": ["phone", "desktop"]}}
    capsys.readouterr()
    assert cli.main(["config", "get", "context.yellow"], FakeRunner()) == 0
    assert capsys.readouterr().out.strip() == "200000"
    assert cli.main(["config", "get", "context.red"], FakeRunner()) == 0  # default shows through
    assert capsys.readouterr().out.strip() == "80%"
    assert cli.main(["config", "get", "nope.x"], FakeRunner()) == 1
    assert cli.main(["config", "get"], FakeRunner()) == 0
    assert json.loads(capsys.readouterr().out)["tts"]["default"] == "kokoro:bm_fable"


def test_unset(home: Path) -> None:
    cli.main(["config", "set", "tts.default", "kokoro:af_heart"], FakeRunner())
    cli.main(["config", "unset", "tts.default"], FakeRunner())
    assert user_cfg(home) == {"tts": {}}


def test_import_keeps_local_keys(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cli.main(["config", "set", "server.publicUrl", "https://mine:5188"], FakeRunner())
    cli.main(["config", "set", "tts.kokoro.model", "/mine/k.onnx"], FakeRunner())
    incoming = {
        "server": {"publicUrl": "https://theirs"},
        "tts": {"default": "kokoro:af_heart", "kokoro": {"model": "/x", "voices": "/y", "speed": 1.1}},
        "machines": [1],
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(incoming)))
    assert cli.main(["config", "import", "-"], FakeRunner()) == 0
    assert user_cfg(home) == {
        "server": {"publicUrl": "https://mine:5188"},
        "tts": {"kokoro": {"model": "/mine/k.onnx", "speed": 1.1}, "default": "kokoro:af_heart"},
    }


def test_push_sends_shareable_config_on_stdin(home: Path) -> None:
    cli.main(["config", "set", "server.publicUrl", "https://mine:5188"], FakeRunner())
    cli.main(["config", "set", "context.red", "250000"], FakeRunner())
    r = FakeRunner()
    assert cli.main(["config", "push", "box", "--remote-dir", "~/rl"], r) == 0
    assert r.calls == [["ssh", "-o", "ConnectTimeout=10", "box", '"$HOME"/rl/.venv/bin/replyline config import -']]
    assert json.loads(r.inputs[0]) == {"server": {}, "context": {"red": 250000}}


def test_push_defaults_to_recorded_machines_and_set_autopushes(home: Path) -> None:
    cli.main(["config", "set", "machines", '[{"host": "box", "dir": "/srv/rl"}]'], FakeRunner())
    r = FakeRunner()
    assert cli.main(["config", "set", "tts.kokoro.speed", "1.3"], r) == 0
    assert r.calls[0][-1] == "/srv/rl/.venv/bin/replyline config import -"
    r = FakeRunner()
    cli.main(["config", "set", "tts.kokoro.speed", "1.4", "--no-push"], r)
    cli.main(["config", "set", "server.publicUrl", "https://x"], r)  # machine-specific: not pushed
    assert r.calls == []


def test_push_without_hosts_fails(home: Path) -> None:
    assert cli.main(["config", "push"], FakeRunner()) == 1


def test_push_include_keys_literal_goes_on_stdin(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from replyline import secrets

    cli.main(["config", "set", "tts.openai.key", "openai"], FakeRunner())
    monkeypatch.setattr(secrets, "describe", lambda n: {"set": n == "openai", "ref": None})
    monkeypatch.setattr(secrets, "get", lambda n: "sk-secret")
    r = FakeRunner()
    assert cli.main(["config", "push", "box", "--include-keys"], r) == 0
    assert r.calls[1][-1] == '"$HOME"/t3-replyline/.venv/bin/replyline config set-key openai --stdin'
    assert r.inputs[1] == "sk-secret"
    assert len(r.calls) == 2  # the gateway key ("ai-gateway") is not set: not pushed
    assert all("sk-secret" not in " ".join(c) for c in r.calls)


def test_push_key_ref() -> None:
    cmd = remote.push_key_cmd("box", "~/rl", "gateway", "op://Employee/rl/key")
    assert cmd[-1].endswith("config set-key gateway --ref op://Employee/rl/key")


def test_rpath() -> None:
    assert remote.rpath("~/a b") == "\"$HOME\"/'a b'"
    assert remote.rpath("/srv/x") == "/srv/x"
