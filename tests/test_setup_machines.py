"""The machines screen: probe, the flags sent to the remote setup, and the parallel install."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from replyline import cli, config
from replyline.setup import machines, wizard
from replyline.setup.runner import Result
from tests.setup_fakes import FakeRunner, home_fixture  # noqa: F401

ANSWERS = machines.Answers("kokoro", "bm_fable", 1.2, 5188, True, True)


class HostRunner(FakeRunner):
    """Fails every command aimed at a host in `bad`; `installed` hosts answer the probe."""

    def __init__(self, bad: set[str] = frozenset(), installed: set[str] = frozenset(), **kw: object) -> None:
        super().__init__(**kw)
        self.bad, self.installed = bad, installed

    def run(self, cmd: list[str], *, mutate: bool = True, input: str | None = None, tty: bool = False) -> Result:
        host = next((h for h in ("box", "mini", "pi") if h in cmd or any(a.startswith(f"{h}:") for a in cmd)), None)
        if host and "BatchMode=yes" in cmd and cmd[-1].startswith("test -x"):
            self.calls.append(cmd)
            if host in self.bad:
                return Result(255, "", "Permission denied (publickey).")
            return Result(0, "installed\n" if host in self.installed else "absent\n")
        if host in self.bad and cmd[0] == "rsync":
            self.calls.append(cmd)
            return Result(12, "", "rsync: connection unexpectedly closed\nrsync error: code 12")
        return super().run(cmd, mutate=mutate, input=input, tty=tty)


def test_flags_are_the_local_answers() -> None:
    assert ANSWERS.flags() == [
        "--yes", "--engine", "kokoro", "--voice", "bm_fable", "--speed", "1.2",
        "--port", "5188", "--tailscale", "--service", "--download-models",
    ]  # fmt: skip
    paid = machines.Answers("gateway", "alloy", 1.0, 5190, False, False, "ai-gateway")
    assert "--download-models" not in paid.flags()
    assert "--no-tailscale" in paid.flags() and "--no-service" in paid.flags()


def test_answers_from_config(home: Path) -> None:
    cfg = config.load()
    cfg["server"]["publicUrl"] = "https://mac.tail1.ts.net:5188"
    a = machines.Answers.from_config(cfg)
    assert (a.engine, a.port, a.tailscale, a.key) == ("kokoro", 5188, True, None)


def test_candidates_probe_each_host(home: Path) -> None:
    r = HostRunner(installed={"box"})
    got = {m["ssh"]: m["state"] for m in machines.candidates(r, "~/t3-replyline")}
    assert got == {"box": "installed"}  # the phone (iOS) is skipped
    r = HostRunner(bad={"box"})
    assert machines.candidates(r, "~/t3-replyline")[0]["state"] == "no ssh"
    assert "ssh box" in machines.rows([{**got_row(), "state": "no ssh"}])[0].detail


def got_row() -> dict:
    return {"ssh": "box", "os": "linux", "sources": ["tailscale"]}


def test_install_all_parallel_one_fails(home: Path) -> None:
    r = HostRunner(bad={"pi"})
    recorded: list[str] = []
    frames: list[bool] = []
    jobs = machines.install_all(
        ["box", "pi"],
        ANSWERS,
        "~/t3-replyline",
        r,
        None,
        on_done=lambda j: recorded.append(j.host),
        show=lambda jobs, done: frames.append(done),
    )
    by = {j.host: j for j in jobs}
    assert by["box"].ok is True and by["pi"].ok is False
    assert by["pi"].error == "copy: rsync error: code 12"
    assert "rsync: connection unexpectedly closed" in by["pi"].log.read_text()
    assert recorded == ["box"]
    assert frames[-1] is True
    setup = [c for c in r.calls if c[-1].startswith('"$HOME"/t3-replyline/.venv/bin/replyline setup')]
    assert len(setup) == 1 and "BatchMode=yes" in setup[0] and "-t" not in setup[0]
    assert setup[0][-1].endswith("setup --yes --engine kokoro --voice bm_fable --speed 1.2 --port 5188 "
                                 "--tailscale --service --download-models")  # fmt: skip


def test_install_copies_key_before_setup(home: Path) -> None:
    r = HostRunner()
    jobs = machines.install_all(["box"], ANSWERS, "~/rl", r, ("ai-gateway", None, "sk-secret"))
    assert jobs[0].ok
    i = next(n for n, c in enumerate(r.calls) if "set-key" in c[-1])
    assert r.calls[i][-1].endswith("config set-key ai-gateway --stdin")
    assert r.inputs[i] == "sk-secret"  # the key goes on stdin, never on the command line
    assert "sk-secret" not in jobs[0].log.read_text()
    assert "setup --yes" in r.calls[i + 1][-1]


def test_status_lines(home: Path) -> None:
    jobs = [machines.Job("box", step="uv sync"), machines.Job("pi", ok=False, error="copy: nope", log=Path("/x.log"))]
    text = "\n".join(machines.status_lines(jobs, 80, done=True))
    assert "Installing on 2 machines" in text and "copy: nope" in text and "/x.log" in text


def test_status_lines_point_to_the_sudo_fix(home: Path) -> None:
    from replyline.setup import tailscale

    err = f"setup: replyline: {tailscale.NEEDS_ROOT}: run once `sudo tailscale serve --bg --https=5188 …`"
    jobs = [machines.Job("box", ok=False, error=err, log=Path("/box.log")), machines.Job("pi", ok=True)]
    text = "\n".join(machines.status_lines(jobs, 80, done=True))
    assert "Enter next: fix tailscale" in text
    assert "tailscale serve needs sudo (next screen)" in text
    assert "/box.log" not in text


def test_record_machine_dedupes(home: Path) -> None:
    r = FakeRunner()
    wizard.record_machine("box", "~/a", r)
    wizard.record_machine("box", "~/b", r)
    cfg = json.loads((home / ".config" / "replyline" / "config.json").read_text())
    assert cfg["machines"] == [{"host": "box", "dir": "~/b"}]


def test_setup_machines_needs_tty(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["setup", "--machines"], FakeRunner()) == 2
    assert "--host" in capsys.readouterr().err


def test_setup_machines_dry_run_lists_plan(home: Path) -> None:
    r = HostRunner(dry_run=True)
    assert cli.main(["setup", "--machines", "--dry-run"], r) == 0
    assert "  box: not installed" in r.lines
    assert any(ln.startswith("would run: rsync") for ln in r.lines)


def test_tailscale_denied_offers_sudo_then_retries(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from replyline.setup import tailscale, tui

    found = [{**got_row(), "state": "not installed", "online": True}]
    monkeypatch.setattr(machines, "candidates", lambda r, d: found)
    monkeypatch.setattr(tui, "checklist", lambda *a, **k: ["box"])
    monkeypatch.setattr(tui, "confirm", lambda *a, **k: True)
    rounds = iter([False, True])

    def screen(hosts: list[str], *a: object) -> list[machines.Job]:
        ok = next(rounds)
        err = "" if ok else f"setup: replyline: {tailscale.NEEDS_ROOT}: run once `sudo …`"
        return [machines.Job(h, ok=ok, error=err) for h in hosts]

    monkeypatch.setattr(machines, "_install_screen", screen)
    r = FakeRunner(interactive=True)
    jobs = machines.run(ANSWERS, "~/t3-replyline", r, lambda *a: None)
    assert [j.ok for j in jobs] == [True]
    sudo = [c for c in r.calls if c[-1].startswith("sudo ")]
    assert sudo == [["ssh", "-o", "ConnectTimeout=10", "-t", "box",
                     "sudo tailscale serve --bg --https=5188 http://127.0.0.1:5188"]]  # fmt: skip
    assert "set --operator" not in " ".join(sudo[0])  # never takes the operator from another user


def test_t3_cli_falls_back_to_newest_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from replyline import paths

    monkeypatch.delenv("T3CODE_CLI_PATH", raising=False)
    monkeypatch.setattr(paths, "HOME", tmp_path)
    assert paths.t3_cli() == tmp_path / ".t3" / "bin" / "t3"
    for v in ("0.1.7", "0.1.10", "0.1.9"):
        (tmp_path / ".t3" / "runtime" / "versions" / v).mkdir(parents=True)
        (tmp_path / ".t3" / "runtime" / "versions" / v / "t3").write_text("")
    assert paths.t3_cli() == tmp_path / ".t3" / "runtime" / "versions" / "0.1.10" / "t3"
