"""The one place setup touches the system. Tests subclass Runner; --dry-run prints instead of acting."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Result:
    code: int
    out: str = ""
    err: str = ""

    @property
    def ok(self) -> bool:
        return self.code == 0


class Runner:
    def __init__(self, dry_run: bool = False, interactive: bool | None = None) -> None:
        self.dry_run = dry_run
        self.interactive = sys.stdin.isatty() and sys.stdout.isatty() if interactive is None else interactive

    def say(self, msg: str) -> None:
        print(msg, flush=True)

    def run(self, cmd: list[str], *, mutate: bool = True, input: str | None = None, tty: bool = False) -> Result:
        """Run a command. With mutate=True it is skipped (printed) under --dry-run. tty: inherit stdio."""
        if self.dry_run and mutate:
            self.say(f"would run: {shlex.join(cmd)}")
            return Result(0)
        try:
            if tty:
                return Result(subprocess.run(cmd, check=False).returncode)
            p = subprocess.run(cmd, input=input, capture_output=True, text=True, check=False, timeout=600)
            return Result(p.returncode, p.stdout, p.stderr)
        except (OSError, subprocess.TimeoutExpired) as e:
            return Result(127, "", str(e))

    def which(self, name: str) -> str | None:
        return shutil.which(name)

    def exists(self, path: Path) -> bool:
        return path.exists()

    def read(self, path: Path) -> str | None:
        try:
            return path.read_text()
        except OSError:
            return None

    def write(self, path: Path, text: str, mode: int | None = None) -> None:
        if self.dry_run:
            short = len(text) < 2000
            self.say(f"would write: {path}" + (":\n" + text.rstrip() if short else f" ({len(text)} bytes)"))
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        if mode is not None:
            os.chmod(path, mode)

    def copy(self, src: Path, dst: Path) -> None:
        if self.dry_run:
            self.say(f"would copy: {src} -> {dst}")
            return
        shutil.copy2(src, dst)

    def remove(self, path: Path) -> None:
        if self.dry_run:
            self.say(f"would remove: {path}")
            return
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)

    def http_status(self, url: str, timeout: float = 3.0) -> int | None:
        """HTTP status for a GET, or None when nothing answers. Any status means the server is up."""
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                return int(r.status)
        except urllib.error.HTTPError as e:
            return int(e.code)
        except (OSError, ValueError):
            return None
