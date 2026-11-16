"""Where Replyline keeps settings, cache and models (macOS and Linux/XDG)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

HOME = Path.home()


def _xdg(var: str, default: Path) -> Path:
    v = os.environ.get(var)
    return Path(v) if v else default


def config_dir() -> Path:
    """Settings, local token and the secrets fallback: ~/.config/replyline."""
    return Path(os.environ.get("REPLYLINE_CONFIG_DIR") or _xdg("XDG_CONFIG_HOME", HOME / ".config") / "replyline")


def cache_dir() -> Path:
    """Audio segments and codes: ~/Library/Caches/replyline (mac), $XDG_CACHE_HOME/replyline (Linux)."""
    if os.environ.get("REPLYLINE_CACHE_DIR"):
        return Path(os.environ["REPLYLINE_CACHE_DIR"])
    if sys.platform == "darwin":
        return HOME / "Library" / "Caches" / "replyline"
    return _xdg("XDG_CACHE_HOME", HOME / ".cache") / "replyline"


def data_dir() -> Path:
    """TTS model files: ~/.local/share/replyline."""
    return Path(os.environ.get("REPLYLINE_DATA_DIR") or _xdg("XDG_DATA_HOME", HOME / ".local" / "share") / "replyline")


def t3_db() -> Path:
    """T3 Code's state database (opened read-only)."""
    return Path(os.environ.get("REPLYLINE_T3_DB") or HOME / ".t3" / "userdata" / "statev2.sqlite")


def t3_cli() -> Path:
    """~/.t3/bin/t3, else the newest ~/.t3/runtime/versions/<v>/t3 (Linux hosts started over SSH have only that)."""
    if os.environ.get("T3CODE_CLI_PATH"):
        return Path(os.environ["T3CODE_CLI_PATH"])
    default = HOME / ".t3" / "bin" / "t3"
    if default.exists():
        return default
    found = sorted((HOME / ".t3" / "runtime" / "versions").glob("*/t3"), key=lambda f: _version(f.parent.name))
    return found[-1] if found else default


def _version(name: str) -> tuple[int, ...]:
    return tuple(int(x) if x.isdigit() else -1 for x in name.split("."))
