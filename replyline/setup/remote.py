"""Other machines over SSH: list targets, install there, push config. No daemon."""

from __future__ import annotations

import json
import shlex
from pathlib import Path

from replyline import paths
from replyline.setup import tailscale
from replyline.setup.runner import Runner

REMOTE_DIR = "~/t3-replyline"
REMOTE_PATH = 'export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"'
RSYNC_EXCLUDES = [".venv", ".git", "__pycache__", ".pytest_cache", ".ruff_cache", "*.pyc"]


def rpath(path: str) -> str:
    """Shell-quote a remote path, keeping a leading ~/ expandable."""
    if path == "~":
        return '"$HOME"'
    if path.startswith("~/"):
        return '"$HOME"/' + shlex.quote(path[2:])
    return shlex.quote(path)


def remote_bin(remote_dir: str) -> str:
    return f"{remote_dir.rstrip('/')}/.venv/bin/replyline"


def t3_environments(runner: Runner) -> list[dict]:
    r = runner.run([str(paths.t3_cli()), "environment", "list", "--json"], mutate=False)
    try:
        envs = json.loads(r.out) if r.ok else []
    except ValueError:
        return []
    out = []
    for e in envs if isinstance(envs, list) else []:
        host = ""
        for u in e.get("urls") or []:
            h = u.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]
            if h.endswith(".ts.net"):
                host = h
                break
        out.append({"name": e.get("label") or "", "dns": host, "online": e.get("status") == "reachable"})
    return out


def targets(runner: Runner) -> list[dict]:
    """T3-linked environments + Tailscale peers, merged by short host name. `ssh` is the host to pass to --host."""
    st = tailscale.status(runner)
    by: dict[str, dict] = {}
    for p in tailscale.peers(st):
        key = (p["dns"].split(".", 1)[0] or p["name"]).lower()
        by[key] = {**p, "ssh": key, "sources": ["tailscale"]}
    for e in t3_environments(runner):
        key = (e["dns"].split(".", 1)[0] if e["dns"] else e["name"]).lower()
        if key in by:
            by[key]["sources"].append("t3")
            by[key]["online"] = by[key]["online"] or e["online"]
        else:
            by[key] = {
                "name": e["name"],
                "dns": e["dns"],
                "os": "",
                "online": e["online"],
                "ssh": key,
                "sources": ["t3"],
            }
    return sorted(by.values(), key=lambda t: ("t3" not in t["sources"], t["name"].lower()))


def ssh(host: str, remote_cmd: str, *, tty: bool = False, batch: bool = False) -> list[str]:
    """batch: never prompt (no password, no host-key question), so a TUI can run it in the background."""
    opts = ["-o", "ConnectTimeout=10", *(["-o", "BatchMode=yes"] if batch else [])]
    return ["ssh", *opts, *(["-t"] if tty else []), host, remote_cmd]


def install_cmds(
    host: str, repo: Path, remote_dir: str, setup_args: list[str], tty: bool, batch: bool = False
) -> list[list[str]]:
    """Copy the repo, `uv sync`, then run setup there with the same flags."""
    d = rpath(remote_dir)
    excludes = [f"--exclude={e}" for e in RSYNC_EXCLUDES]
    target = f"{host}:{remote_dir.rstrip('/')}/"
    rsh = ["-e", "ssh -o BatchMode=yes -o ConnectTimeout=10"] if batch else []
    return [
        ssh(host, f"mkdir -p {d}", batch=batch),
        ["rsync", "-az", *rsh, *excludes, f"{repo}/", target],
        ssh(host, f"{REMOTE_PATH}; cd {d} && uv sync --quiet", batch=batch),
        ssh(host, f"{rpath(remote_bin(remote_dir))} setup {shlex.join(setup_args)}".rstrip(), tty=tty, batch=batch),
    ]


def probe_cmd(host: str, remote_dir: str) -> list[str]:
    """Prints `installed` or `absent`; fails (255) when ssh cannot log in without a prompt."""
    b = rpath(remote_bin(remote_dir))
    return [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=5",
        host,
        f"test -x {b} && echo installed || echo absent",
    ]


def push_config_cmd(host: str, remote_dir: str) -> list[str]:
    """Remote `replyline config import -` reads the JSON on stdin and keeps its machine-specific keys."""
    return ssh(host, f"{rpath(remote_bin(remote_dir))} config import -")


def push_key_cmd(host: str, remote_dir: str, name: str, ref: str | None, batch: bool = False) -> list[str]:
    """Literal keys travel on stdin, never on the command line."""
    tail = f"--ref {shlex.quote(ref)}" if ref else "--stdin"
    return ssh(host, f"{rpath(remote_bin(remote_dir))} config set-key {shlex.quote(name)} {tail}", batch=batch)


def forward_args(argv: list[str]) -> list[str]:
    """setup argv for the remote run: drop --host/--remote-dir (and their values)."""
    out, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--host", "--remote-dir"):
            skip = True
            continue
        if a.startswith(("--host=", "--remote-dir=")):
            continue
        out.append(a)
    return out
