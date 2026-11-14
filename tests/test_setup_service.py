"""launchd plist and systemd unit rendering, and the commands that load them."""

from __future__ import annotations

import plistlib
from pathlib import Path

import pytest

from replyline.setup import service
from replyline.setup.runner import Result
from tests.setup_fakes import FakeRunner, home_fixture  # noqa: F401

BIN = Path("/r/.venv/bin/replyline")
LOG = Path("/c/replyline.log")


def test_plist() -> None:
    p = plistlib.loads(service.render_plist(BIN, 5188, "/opt/homebrew/bin:/usr/bin", LOG).encode())
    assert p["Label"] == "is.rebar.replyline"
    assert p["ProgramArguments"] == [str(BIN), "serve", "--port", "5188"]
    assert p["KeepAlive"] is True and p["RunAtLoad"] is True
    assert p["EnvironmentVariables"]["PATH"] == "/opt/homebrew/bin:/usr/bin"
    assert p["StandardOutPath"] == p["StandardErrorPath"] == str(LOG)


def test_unit_quotes_paths_with_spaces() -> None:
    u = service.render_unit(Path("/home/a b/.venv/bin/replyline"), 5190, "/usr/bin", LOG)
    assert 'ExecStart="/home/a b/.venv/bin/replyline" serve --port 5190' in u
    assert "Environment=PATH=/usr/bin" in u
    assert "Restart=always" in u and "WantedBy=default.target" in u


def test_env_path_dedupes_and_keeps_order() -> None:
    assert service.env_path(["/x", "/usr/bin"]).split(":")[:3] == ["/x", "/usr/bin", "/opt/homebrew/bin"]


def test_install_mac(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "platform", lambda: "mac")
    r = FakeRunner()
    service.install(BIN, 5188, "/usr/bin", r)
    f = home / "Library" / "LaunchAgents" / "is.rebar.replyline.plist"
    assert plistlib.loads(f.read_bytes())["ProgramArguments"][0] == str(BIN)
    assert r.ran("launchctl", "bootout") and r.ran("launchctl", "bootstrap")
    assert service.uninstall(r)
    assert not f.exists()


def test_install_linux(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "platform", lambda: "linux")
    r = FakeRunner()
    service.install(BIN, 5188, "/usr/bin", r)
    assert (home / ".config" / "systemd" / "user" / "replyline.service").is_file()
    assert r.calls == [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "enable", "replyline.service"],
        ["systemctl", "--user", "restart", "replyline.service"],
    ]


def test_install_failure_raises(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "platform", lambda: "mac")
    r = FakeRunner()
    r.respond(["launchctl", "bootstrap"], Result(5, "", "Bootstrap failed: 5"))
    with pytest.raises(RuntimeError, match="Bootstrap failed"):
        service.install(BIN, 5188, "/usr/bin", r)


def test_running_mac(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "platform", lambda: "mac")
    r = FakeRunner()
    r.respond(["launchctl", "print"], Result(0, "state = running\n"))
    assert service.running(r)
