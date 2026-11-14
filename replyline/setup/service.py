"""Run `replyline serve` as a user service: launchd (macOS) or a systemd user unit (Linux)."""

from __future__ import annotations

import os
import plistlib
import sys
from pathlib import Path

from replyline import paths
from replyline.setup.runner import Runner

LABEL = "is.rebar.replyline"
UNIT = "replyline.service"
BASE_PATH = ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]


def platform() -> str:
    return "mac" if sys.platform == "darwin" else "linux"


def log_file() -> Path:
    return paths.cache_dir() / "replyline.log"


def service_file(plat: str | None = None) -> Path:
    home = Path.home()
    if (plat or platform()) == "mac":
        return home / "Library" / "LaunchAgents" / f"{LABEL}.plist"
    return home / ".config" / "systemd" / "user" / UNIT


def env_path(extra_dirs: list[str]) -> str:
    """PATH for the service: dirs of the tools we found (ffmpeg, t3...) first, then the usual ones."""
    out: list[str] = []
    for d in [*extra_dirs, *BASE_PATH]:
        if d and d not in out:
            out.append(d)
    return ":".join(out)


def render_plist(bin_path: Path, port: int, path_env: str, log: Path) -> str:
    return plistlib.dumps(
        {
            "Label": LABEL,
            "ProgramArguments": [str(bin_path), "serve", "--port", str(port)],
            "EnvironmentVariables": {"PATH": path_env},
            "RunAtLoad": True,
            "KeepAlive": True,
            "StandardOutPath": str(log),
            "StandardErrorPath": str(log),
        }
    ).decode()


def _systemd_quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"' if any(c in s for c in ' "\\') else s


def render_unit(bin_path: Path, port: int, path_env: str, log: Path) -> str:
    return (
        "[Unit]\n"
        "Description=Replyline (read-aloud and turn widgets for T3 Code)\n"
        "After=network-online.target\n\n"
        "[Service]\n"
        f"ExecStart={_systemd_quote(str(bin_path))} serve --port {port}\n"
        f"Environment={_systemd_quote('PATH=' + path_env)}\n"
        "Restart=always\n"
        "RestartSec=2\n"
        f"StandardOutput=append:{log}\n"
        f"StandardError=append:{log}\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def _domain() -> str:
    return f"gui/{os.getuid()}"


def install(bin_path: Path, port: int, path_env: str, runner: Runner) -> None:
    plat = platform()
    f, log = service_file(plat), log_file()
    if not runner.dry_run:
        log.parent.mkdir(parents=True, exist_ok=True)
    if plat == "mac":
        runner.write(f, render_plist(bin_path, port, path_env, log))
        runner.run(["launchctl", "bootout", f"{_domain()}/{LABEL}"])  # fine if it was not loaded
        r = runner.run(["launchctl", "bootstrap", _domain(), str(f)])
    else:
        runner.write(f, render_unit(bin_path, port, path_env, log))
        runner.run(["systemctl", "--user", "daemon-reload"])
        r = runner.run(["systemctl", "--user", "enable", UNIT])
        if r.ok:
            r = runner.run(["systemctl", "--user", "restart", UNIT])
    if not r.ok:
        raise RuntimeError(f"could not start the service: {r.err.strip() or r.out.strip()}")


def uninstall(runner: Runner) -> bool:
    plat = platform()
    f = service_file(plat)
    if plat == "mac":
        runner.run(["launchctl", "bootout", f"{_domain()}/{LABEL}"])
    else:
        runner.run(["systemctl", "--user", "disable", "--now", UNIT])
    if not runner.exists(f):
        return False
    runner.remove(f)
    if plat == "linux":
        runner.run(["systemctl", "--user", "daemon-reload"])
    return True


def running(runner: Runner) -> bool:
    if platform() == "mac":
        r = runner.run(["launchctl", "print", f"{_domain()}/{LABEL}"], mutate=False)
        return r.ok and "state = running" in r.out
    return runner.run(["systemctl", "--user", "is-active", "--quiet", UNIT], mutate=False).ok
