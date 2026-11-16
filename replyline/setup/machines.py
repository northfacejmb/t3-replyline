"""The machines screen: pick other machines and install Replyline on them, in parallel, from this one.

Rows come from `remote.targets` (T3-linked environments + Tailscale peers). Each host is probed over
ssh in BatchMode, so a host that would ask for a password shows `no ssh` instead of hanging.
Remote setup runs with `--yes` and the answers given here, so it never asks a question.
"""

from __future__ import annotations

import shlex
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from replyline import config, paths, tts
from replyline.setup import remote, tailscale, tui
from replyline.setup.runner import Runner

OS_OK = ("", "linux", "macOS")
STEPS = ("copy", "uv sync", "key", "setup")


@dataclass
class Answers:
    """What the remote `setup --yes` should do. key: the secret name of a paid engine, else None."""

    engine: str
    voice: str
    speed: float
    port: int
    tailscale: bool
    service: bool
    key: str | None = None

    @classmethod
    def from_config(cls, cfg: dict) -> Answers:
        from replyline.setup import doctor

        engine, voice = tts.split(tts.default_voice(cfg["tts"]))
        s = tts.settings(cfg["tts"], engine)
        url = cfg["server"].get("publicUrl") or ""
        return cls(
            engine,
            voice,
            float(s.get("speed") or 1.0),
            int(cfg["server"]["port"]),
            ".ts.net" in url,
            True,
            doctor.key_name({engine: s}, engine),
        )

    def flags(self) -> list[str]:
        out = ["--yes", "--engine", self.engine, "--voice", self.voice, "--speed", f"{self.speed:g}"]
        out += ["--port", str(self.port), "--tailscale" if self.tailscale else "--no-tailscale"]
        out += ["--service" if self.service else "--no-service"]
        if self.engine == "kokoro":
            out.append("--download-models")
        return out


@dataclass
class Job:
    host: str
    step: str = "queued"
    ok: bool | None = None
    error: str = ""
    log: Path | None = None
    key: bool = False  # a key is copied, so the "key" step shows
    started: float = field(default_factory=time.monotonic)


def probe(host: str, remote_dir: str, runner: Runner) -> str:
    r = runner.run(remote.probe_cmd(host, remote_dir), mutate=False)
    if not r.ok:
        return "no ssh"
    return "installed" if "installed" in r.out else "not installed"


def candidates(runner: Runner, remote_dir: str) -> list[dict]:
    """Online machines with a usable OS, each with a `state` from a parallel ssh probe."""
    ts = [t for t in remote.targets(runner) if t["online"] and t["os"] in OS_OK]
    with ThreadPoolExecutor(max_workers=8) as pool:
        states = list(pool.map(lambda t: probe(t["ssh"], remote_dir, runner), ts))
    return [{**t, "state": s} for t, s in zip(ts, states, strict=True)]


def rows(machines: list[dict]) -> list[tui.Row]:
    out = []
    for m in machines:
        where = ", ".join(m["sources"])
        fix = f"  ·  run `ssh {m['ssh']}` once" if m["state"] == "no ssh" else ""
        out.append(tui.Row(m["ssh"], m["ssh"], f"{m['state']:<14} {m['os'] or '?':<6} {where}{fix}"))
    return out


def key_payload(name: str) -> tuple[str | None, str | None]:
    """(reference, literal value) of a stored key. A reference is copied as-is."""
    from replyline import secrets

    d = secrets.describe(name)
    if not d.get("set"):
        return None, None
    ref = d.get("ref")
    return (ref, None) if ref else (None, secrets.get(name))


def install_one(
    job: Job, answers: Answers, remote_dir: str, runner: Runner, key: tuple[str, str | None, str | None] | None
) -> None:
    """Run the install steps for one host, updating `job` as it goes. Output goes to job.log."""
    from replyline.setup.wizard import REPO

    mkdir, copy, sync, setup = remote.install_cmds(job.host, REPO, remote_dir, answers.flags(), tty=False, batch=True)
    steps: list[tuple[str, list[str], str | None]] = [
        ("copy", mkdir, None),
        ("copy", copy, None),
        ("uv sync", sync, None),
    ]
    if key:
        name, ref, value = key
        steps.append(("key", remote.push_key_cmd(job.host, remote_dir, name, ref, batch=True), value))
    steps.append(("setup", setup, None))
    assert job.log is not None
    with open(job.log, "w") as log:
        for step, cmd, stdin in steps:
            job.step = step
            log.write(f"$ {' '.join(cmd)}\n")
            r = runner.run(cmd, input=stdin)
            log.write(r.out + r.err + f"[exit {r.code}]\n")
            log.flush()
            if not r.ok:
                lines = [ln for ln in (r.err or r.out).strip().splitlines() if ln.strip()]
                job.ok, job.error = False, f"{step}: {lines[-1] if lines else f'exit {r.code}'}"
                return
    job.step, job.ok = "done", True


def needs_sudo(job: Job) -> bool:
    return job.ok is False and tailscale.NEEDS_ROOT in job.error


def status_lines(jobs: list[Job], width: int, done: bool) -> list[str]:
    blocked = done and any(needs_sudo(j) for j in jobs)
    head = f"{tui.BOLD}  ◆ Installing on {len(jobs)} machine{'s' if len(jobs) != 1 else ''}{tui.OFF}  "
    head += f"{tui.DIM}{'Enter next: fix tailscale' if blocked else 'Enter close' if done else 'working…'}{tui.OFF}"
    lines = [head, ""]
    spin = "◐◓◑◒"[int(time.monotonic() * 6) % 4]
    col = max((len(j.host) for j in jobs), default=8)
    for j in jobs:
        if j.ok is True:
            mark, text = f"{tui.GREEN}✓{tui.OFF}", "installed"
        elif needs_sudo(j):
            mark, text = f"{tui.YELLOW}!{tui.OFF}", "tailscale serve needs sudo (next screen)"
        elif j.ok is False:
            mark, text = f"{tui.RED}✗{tui.OFF}", tui._fit(j.error, max(width - col - 10, 10))
        else:
            steps = [s for s in STEPS if s != "key" or j.key]
            trail = " → ".join(s if s != j.step else f"{tui.CYAN}{s}{tui.OFF}" for s in steps)
            mark, text = f"{tui.CYAN}{spin}{tui.OFF}", trail if j.step != "queued" else "queued"
        lines.append(f"  {mark}  {j.host.ljust(col)}  {text}")
    if done:
        failed = [j for j in jobs if j.ok is False and not needs_sudo(j)]
        lines.append("")
        for j in failed:
            lines.append(f"  {tui.DIM}{j.host} log: {j.log}{tui.OFF}")
    return lines


def install_all(
    hosts: list[str],
    answers: Answers,
    remote_dir: str,
    runner: Runner,
    key: tuple[str, str | None, str | None] | None,
    on_done: Callable[[Job], None] | None = None,
    show: Callable[[list[Job], bool], None] | None = None,
) -> list[Job]:
    """Install on every host at once. `show(jobs, finished)` redraws; called often while it runs."""
    logs = paths.cache_dir() / "install-logs"
    logs.mkdir(parents=True, exist_ok=True)
    jobs = [Job(h, log=logs / f"{h}.log", key=key is not None) for h in hosts]
    threads = [threading.Thread(target=install_one, args=(j, answers, remote_dir, runner, key)) for j in jobs]
    for t in threads:
        t.start()
    while any(t.is_alive() for t in threads):
        if show:
            show(jobs, False)
        time.sleep(0.15)
    for t in threads:
        t.join()
    for j in jobs:
        if j.ok and on_done:
            on_done(j)
    if show:
        show(jobs, True)
    return jobs


def run(answers: Answers, remote_dir: str, runner: Runner, record: Callable[[str, str, Runner], None]) -> list[Job]:
    """The interactive flow: probe, pick, (copy key?), install in parallel with a live screen."""
    say = runner.say
    say("looking for other machines (T3 environments, Tailscale peers)…")
    found = candidates(runner, remote_dir)
    if not found:
        say("no other online machines found")
        return []
    if runner.dry_run:
        for m in found:
            say(f"  {m['ssh']}: {m['state']}")
        for h in [m["ssh"] for m in found if m["state"] != "no ssh"]:
            for cmd in remote.install_cmds(h, Path("<repo>"), remote_dir, answers.flags(), tty=False, batch=True):
                say("would run: " + " ".join(cmd))
        return []
    picked = tui.checklist("Install Replyline on other machines", rows(found))
    if not picked:
        return []
    key = None
    if answers.key:
        ref, value = key_payload(answers.key)
        if (ref or value) and tui.confirm(f"Copy the {answers.key!r} key to these machines?"):
            key = (answers.key, ref, value)
    record_ = lambda j: record(j.host, remote_dir, runner)
    jobs = {j.host: j for j in _install_screen(picked, answers, remote_dir, runner, key, record_)}
    blocked = [h for h, j in jobs.items() if needs_sudo(j)]
    if blocked and tui.confirm(f"Allow tailscale serve on {', '.join(blocked)}? (asks your sudo password)"):
        fixed = [h for h in blocked if fix_tailscale(h, answers.port, runner)]
        if fixed:
            jobs.update({j.host: j for j in _install_screen(fixed, answers, remote_dir, runner, key, record_)})
    for j in jobs.values():
        say(f"  {'✓' if j.ok else '✗'} {j.host}: {'installed' if j.ok else j.error + f' (log {j.log})'}")
    if any(j.ok for j in jobs.values()):
        say(f"recorded in {config.config_file()}; `replyline config set` now pushes to them")
    return list(jobs.values())


def fix_tailscale(host: str, port: int, runner: Runner) -> bool:
    """One-time `sudo tailscale serve` on the host, in this terminal so sudo can ask for the password.

    This adds a serve entry only; it does not change the Tailscale operator (another user may own it).
    """
    cmd = "sudo " + shlex.join(tailscale.serve_cmd(port))
    runner.say(f"{host}: {cmd}")
    r = runner.run(remote.ssh(host, cmd, tty=True), tty=True)
    if not r.ok:
        runner.say(f"{host}: sudo tailscale serve failed (exit {r.code})")
    return r.ok


def _install_screen(
    hosts: list[str],
    answers: Answers,
    remote_dir: str,
    runner: Runner,
    key: tuple[str, str | None, str | None] | None,
    on_done: Callable[[Job], None],
) -> list[Job]:
    with tui.screen(mouse=False) as s:

        def show(jobs: list[Job], finished: bool) -> None:
            s.draw(status_lines(jobs, s.size()[0], finished))

        jobs = install_all(hosts, answers, remote_dir, runner, key, on_done=on_done, show=show)
        while not any(k in ("enter", "esc", "ctrl-c") for k in s.read_keys()):
            pass
    return jobs
