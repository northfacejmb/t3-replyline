"""`replyline setup` / `uninstall`: flags, no-TTY behavior, dry run."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from replyline import cli
from replyline.setup import service, tailscale, wizard
from replyline.setup.runner import Result
from tests.setup_fakes import FakeRunner, home_fixture, kokoro_files  # noqa: F401

BIN = "/r/.venv/bin/replyline"


@pytest.fixture(autouse=True)
def mac(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "platform", lambda: "mac")


def full_flags(home: Path) -> list[str]:
    m, v = kokoro_files(home)
    return ["setup", "--yes", "--kokoro-model", str(m), "--kokoro-voices", str(v), "--bin", BIN]


def cfg(home: Path) -> dict:
    return json.loads((home / ".config" / "replyline" / "config.json").read_text())


def test_parser_flags() -> None:
    a = cli.build_parser().parse_args(["setup", "--no-tailscale", "--claude", "--no-codex", "--speed", "1.2"])
    assert (a.tailscale, a.claude, a.codex, a.speed, a.service) == (False, True, False, 1.2, None)


def test_full_non_interactive_setup(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (home / ".claude").mkdir()  # claude present, codex absent -> hooks default to claude only
    r = FakeRunner()
    assert cli.main([*full_flags(home), "--voice", "bm_fable", "--speed", "1.2"], r) == 0
    c = cfg(home)
    assert c["server"] == {"port": 5188, "publicUrl": "https://mac.tail1.ts.net:5188"}
    m, v = kokoro_files(home)
    assert c["tts"]["default"] == "kokoro:bm_fable" and c["tts"]["favorites"] == ["kokoro:bm_fable"]
    assert c["tts"]["kokoro"] == {"speed": 1.2, "model": str(m.resolve()), "voices": str(v.resolve())}
    assert ["tailscale", "serve", "--bg", "--https=5188", "http://127.0.0.1:5188"] in r.calls
    assert r.ran("launchctl", "bootstrap")
    assert (home / "Library" / "LaunchAgents" / "is.rebar.replyline.plist").is_file()
    assert "replyline hook claude prompt" in (home / ".claude" / "settings.json").read_text()
    assert not (home / ".codex" / "hooks.json").exists()


def test_rerun_is_idempotent(home: Path) -> None:
    flags = [*full_flags(home), "--claude", "--codex"]
    cli.main(flags, FakeRunner())
    snap = {p: p.read_text() for p in (home / ".claude" / "settings.json", home / ".codex" / "hooks.json")}
    cli.main(flags, FakeRunner())
    assert {p: p.read_text() for p in snap} == snap
    assert len(list((home / ".claude").glob("settings.json.bak-replyline-*"))) == 0  # file did not exist before


def test_dry_run_changes_nothing(home: Path) -> None:
    (home / ".claude").mkdir()
    r = FakeRunner()
    assert cli.main([*full_flags(home), "--dry-run"], r) == 0
    assert not (home / ".config" / "replyline").exists()
    assert not (home / "Library").exists()
    assert not (home / ".claude" / "settings.json").exists()
    assert r.calls == [["tailscale", "status", "--json"]]  # reads only
    assert "would run: tailscale serve --bg --https=5188" in r.out
    assert "UserPromptSubmit: /r/.venv/bin/replyline hook claude prompt" in r.out


def test_no_tty_missing_kokoro_names_flag(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["setup", "--no-tailscale", "--no-service"], FakeRunner()) == 2
    assert "--download-models" in capsys.readouterr().err


def test_download_models_flag(home: Path) -> None:
    r = FakeRunner()
    assert cli.main(["setup", "--yes", "--download-models", "--no-tailscale", "--no-service"], r) == 0
    urls = [c[-1] for c in r.calls if c[0] == "curl"]
    assert urls == [wizard.KOKORO_URL + "kokoro-v1.0.onnx", wizard.KOKORO_URL + "voices-v1.0.bin"]


def test_missing_ffmpeg_errors(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    r = FakeRunner()
    del r.tools["ffmpeg"]
    assert cli.main(full_flags(home), r) == 2
    assert "ffmpeg" in capsys.readouterr().err


def test_tailscale_down_names_flags(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    r = FakeRunner()
    r.respond(["tailscale", "status"], Result(1, "", "not running"))
    assert cli.main(full_flags(home), r) == 2
    assert "--public-url" in capsys.readouterr().err


def test_no_tailscale_with_public_url(home: Path) -> None:
    r = FakeRunner()
    assert cli.main([*full_flags(home), "--no-tailscale", "--public-url", "https://x:1", "--no-service"], r) == 0
    assert cfg(home)["server"]["publicUrl"] == "https://x:1"
    assert not r.ran("tailscale", "serve")


@pytest.fixture
def paid(monkeypatch: pytest.MonkeyPatch) -> dict:
    """Stored keys by name; store["tested"] holds the tts.test calls (never a real API call)."""
    from replyline import secrets, tts

    store: dict = {"tested": []}
    monkeypatch.setattr(wizard, "engines", lambda: ["kokoro", "gateway"])
    monkeypatch.setattr(secrets, "set_ref", lambda n, ref: store.update({n: ref}))
    monkeypatch.setattr(secrets, "set_value", lambda n, v: store.update({n: v}) or "keychain")
    monkeypatch.setattr(tts, "test", lambda c: store["tested"].append(c) or {"ok": True, "error": None})
    return store


def test_paid_engine_without_key_names_flag(home: Path, paid: dict, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(PAID, FakeRunner()) == 2
    assert "--key-ref" in capsys.readouterr().err


PAID = ["setup", "--yes", "--engine", "gateway", "--voice", "Puck", "--no-tailscale", "--no-service"]


def test_paid_engine_key_stored_under_engine_secret(home: Path, paid: dict) -> None:
    r = FakeRunner()
    assert cli.main([*PAID, "--key-env", "AI_GATEWAY_API_KEY", "--speed", "1.1"], r) == 0
    assert paid == {
        "ai-gateway": "env:AI_GATEWAY_API_KEY",
        "tested": [{"engine": "gateway", "voice": "Puck", "speed": 1.1}],
    }
    assert "test call: ok" in r.out
    t = cfg(home)["tts"]
    assert t["default"] == "gateway:Puck" and t["favorites"] == ["kokoro:bm_fable", "gateway:Puck"]
    assert t["gateway"] == {"speed": 1.1}


def test_paid_engine_key_name_override(home: Path, paid: dict) -> None:
    assert cli.main([*PAID, "--key-ref", "op://V/rl/key", "--key-name", "my-gw", "--no-key-test"], FakeRunner()) == 0
    assert paid == {"my-gw": "op://V/rl/key", "tested": []}
    assert cfg(home)["tts"]["gateway"]["key"] == "my-gw"


def test_paid_engine_keeps_a_key_already_set(home: Path, paid: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    """A rerun (or a remote setup after `config set-key`) keeps the stored key instead of asking."""
    from replyline import secrets

    monkeypatch.setattr(secrets, "describe", lambda n: {"set": n == "ai-gateway"})
    r = FakeRunner()
    assert cli.main(PAID, r) == 0
    assert "key 'ai-gateway': already set" in r.out
    assert paid == {"tested": [{"engine": "gateway", "voice": "Puck", "speed": 1.0}]}


def test_paid_engine_failed_test_call_errors(
    home: Path, paid: dict, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from replyline import tts

    monkeypatch.setattr(tts, "test", lambda c: {"ok": False, "error": "speech API 401"})
    assert cli.main([*PAID, "--key-env", "AI_GATEWAY_API_KEY"], FakeRunner()) == 2
    assert "test call failed: speech API 401" in capsys.readouterr().err


def test_unknown_engine(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["setup", "--yes", "--engine", "nope", "--voice", "x"], FakeRunner()) == 2
    assert "unknown engine" in capsys.readouterr().err


def test_uninstall_needs_yes_without_tty(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["uninstall"], FakeRunner()) == 2
    assert "--yes" in capsys.readouterr().err


def test_uninstall(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cli.main([*full_flags(home), "--claude", "--codex"], FakeRunner())
    monkeypatch.setattr(tailscale, "serving", lambda r, port: True)
    r = FakeRunner()
    assert cli.main(["uninstall", "--yes"], r) == 0
    assert ["tailscale", "serve", "--https=5188", "off"] in r.calls
    assert not (home / "Library" / "LaunchAgents" / "is.rebar.replyline.plist").exists()
    assert "replyline hook" not in (home / ".claude" / "settings.json").read_text()
    assert (home / ".config" / "replyline" / "config.json").exists()
    assert cli.main(["uninstall", "--yes", "--purge"], FakeRunner()) == 0
    assert not (home / ".config" / "replyline").exists()


DENIED = "Access denied: serve config denied\nTo not require root, use 'sudo tailscale set --operator=$USER' once."


def test_tailscale_denied_names_the_sudo_command(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    r = FakeRunner()
    r.respond(["tailscale", "serve", "--bg"], Result(1, "", DENIED))
    assert cli.main(full_flags(home), r) == 2
    err = capsys.readouterr().err
    assert tailscale.NEEDS_ROOT in err
    assert "sudo tailscale serve --bg --https=5188 http://127.0.0.1:5188" in err


def test_tailscale_already_serving_is_skipped(home: Path) -> None:
    r = FakeRunner()
    web = {"Web": {"mac.tail1.ts.net:5188": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:5188"}}}}}
    r.respond(["tailscale", "serve", "status", "--json"], Result(0, json.dumps(web)))
    r.respond(["tailscale", "serve", "--bg"], Result(1, "", DENIED))  # would fail if it ran
    assert cli.main(full_flags(home), r) == 0
    assert not r.ran("tailscale", "serve", "--bg")
    assert "(already serving)" in r.out
