"""Fakes for the setup/CLI tests: a Runner that records commands instead of running them, and a temp HOME."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from replyline.setup.runner import Result, Runner

TS_STATUS = {
    "Self": {"DNSName": "mac.tail1.ts.net."},
    "Peer": {
        "a": {"HostName": "box", "DNSName": "box.tail1.ts.net.", "OS": "linux", "Online": True},
        "b": {"HostName": "phone", "DNSName": "phone.tail1.ts.net.", "OS": "iOS", "Online": True},
    },
}


class FakeRunner(Runner):
    """Records every command; answers from `responses` (first matching argv prefix wins). Files are real (temp HOME)."""

    def __init__(self, dry_run: bool = False, interactive: bool = False) -> None:
        super().__init__(dry_run=dry_run, interactive=interactive)
        self.calls: list[list[str]] = []
        self.inputs: list[str | None] = []
        self.lines: list[str] = []
        self.responses: list[tuple[list[str], Result]] = [
            (["tailscale", "status", "--json"], Result(0, json.dumps(TS_STATUS))),
        ]
        self.tools = {t: f"/usr/bin/{t}" for t in ("ffmpeg", "ffprobe", "tailscale", "uv")}
        self.http: dict[str, int | None] = {}

    def say(self, msg: str) -> None:
        self.lines.append(msg)

    def respond(self, prefix: list[str], result: Result) -> None:
        self.responses.insert(0, (prefix, result))

    def run(self, cmd: list[str], *, mutate: bool = True, input: str | None = None, tty: bool = False) -> Result:
        if self.dry_run and mutate:
            self.say("would run: " + " ".join(cmd))
            return Result(0)
        self.calls.append(cmd)
        self.inputs.append(input)
        for prefix, result in self.responses:
            if cmd[: len(prefix)] == prefix:
                return result
        return Result(0)

    def which(self, name: str) -> str | None:
        return self.tools.get(name)

    def http_status(self, url: str, timeout: float = 3.0) -> int | None:
        return self.http.get(url)

    def ran(self, *prefix: str) -> bool:
        return any(c[: len(prefix)] == list(prefix) for c in self.calls)

    @property
    def out(self) -> str:
        return "\n".join(self.lines)


@pytest.fixture(name="home")
def home_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A temp HOME with Replyline's dirs, T3 db and CLI paths pointed inside it."""
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("REPLYLINE_CONFIG_DIR", str(h / ".config" / "replyline"))
    monkeypatch.setenv("REPLYLINE_CACHE_DIR", str(h / "cache"))
    monkeypatch.setenv("REPLYLINE_DATA_DIR", str(h / "data"))
    monkeypatch.setenv("REPLYLINE_T3_DB", str(h / "t3.sqlite"))
    monkeypatch.setenv("T3CODE_CLI_PATH", str(h / "t3"))
    return h


def kokoro_files(home: Path) -> tuple[Path, Path]:
    d = home / "models"
    d.mkdir(exist_ok=True)
    m, v = d / "kokoro-v1.0.onnx", d / "voices-v1.0.bin"
    m.write_bytes(b"x")
    v.write_bytes(b"x")
    return m, v
