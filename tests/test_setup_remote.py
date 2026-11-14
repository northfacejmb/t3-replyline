"""Multi-machine: target listing and the SSH install plan."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from replyline import cli
from replyline.setup import remote
from replyline.setup.runner import Result
from tests.setup_fakes import FakeRunner, home_fixture  # noqa: F401

ENVS = [
    {"label": "box", "urls": ["http://box.tail1.ts.net:3773"], "status": "reachable"},
    {"label": "relay-only", "urls": ["https://x.t3coderelay.com"], "status": "unreachable"},
]


def test_targets_merge_t3_and_tailscale(home: Path) -> None:
    r = FakeRunner()
    r.respond([str(home / "t3"), "environment", "list", "--json"], Result(0, json.dumps(ENVS)))
    ts = {t["ssh"]: t for t in remote.targets(r)}
    assert ts["box"]["sources"] == ["tailscale", "t3"]
    assert ts["relay-only"]["sources"] == ["t3"]
    assert ts["phone"]["os"] == "iOS"
    assert list(ts)[:2] == ["box", "relay-only"]  # T3-linked first


def test_forward_args_drops_host() -> None:
    argv = ["--yes", "--host", "a", "--host=b", "--remote-dir", "~/x", "--port", "5190"]
    assert remote.forward_args(argv) == ["--yes", "--port", "5190"]


def test_setup_host_runs_install_plan(home: Path) -> None:
    r = FakeRunner()
    assert cli.main(["setup", "--host", "box", "--yes", "--port", "5190", "--codex"], r) == 0
    assert [c[0] for c in r.calls] == ["ssh", "rsync", "ssh", "ssh"]
    assert r.calls[1][-1] == "box:~/t3-replyline/"
    assert "uv sync" in r.calls[2][-1]
    assert r.calls[3][-1] == '"$HOME"/t3-replyline/.venv/bin/replyline setup --yes --port 5190 --codex'
    cfg = json.loads((home / ".config" / "replyline" / "config.json").read_text())
    assert cfg["machines"] == [{"host": "box", "dir": "~/t3-replyline"}]


def test_setup_host_failure_reports(home: Path) -> None:
    r = FakeRunner()
    r.respond(["rsync"], Result(23, "", "rsync: connection refused"))
    assert cli.main(["setup", "--host", "box", "--yes"], r) == 2
    assert not (home / ".config" / "replyline" / "config.json").exists()


def test_hosts_json(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["hosts", "--json"], FakeRunner()) == 0
    assert {t["ssh"] for t in json.loads(capsys.readouterr().out)} == {"box", "phone"}
