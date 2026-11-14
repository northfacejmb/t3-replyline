"""Add and remove our entries in harness hook files (Claude settings.json, Codex hooks.json).

Ours = any hook whose command contains "replyline hook". Every other hook is left as is.
The file is backed up (timestamped copy) before every write; nothing is written when nothing changes.
"""

from __future__ import annotations

import json
import shlex
import time
from pathlib import Path

from replyline.setup.runner import Runner

MARK = "replyline hook"
EVENTS = {"UserPromptSubmit": "prompt", "Stop": "stop"}
TIMEOUT = 5


def settings_file(harness: str) -> Path:
    home = Path.home()
    return {"claude": home / ".claude" / "settings.json", "codex": home / ".codex" / "hooks.json"}[harness]


def command(bin_path: Path, harness: str, event: str) -> str:
    return f"{shlex.quote(str(bin_path))} hook {harness} {event}"


def _ours(hook: dict) -> bool:
    return MARK in str(hook.get("command", ""))


def strip(data: dict) -> dict:
    """A copy of `data` without our hooks (empty groups and events removed)."""
    data = json.loads(json.dumps(data))
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return data
    for event in list(hooks):
        groups = []
        for g in hooks[event] if isinstance(hooks[event], list) else []:
            if isinstance(g, dict) and isinstance(g.get("hooks"), list):
                kept = [h for h in g["hooks"] if not (isinstance(h, dict) and _ours(h))]
                if not kept and g["hooks"]:
                    continue
                g = {**g, "hooks": kept}
            groups.append(g)
        if groups:
            hooks[event] = groups
        elif hooks[event] != groups:
            del hooks[event]
    return data


def _commands(data: dict, event: str) -> list[str]:
    hooks = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
    groups = hooks.get(event) if isinstance(hooks.get(event), list) else []
    return [
        str(h.get("command"))
        for g in groups
        if isinstance(g, dict) and isinstance(g.get("hooks"), list)
        for h in g["hooks"]
        if isinstance(h, dict) and _ours(h)
    ]


def add(data: dict, bin_path: Path, harness: str) -> dict:
    """A copy of `data` with exactly one of our hooks per event (prompt + stop). Unchanged if already so."""
    if all(_commands(data, e) == [command(bin_path, harness, ev)] for e, ev in EVENTS.items()):
        return json.loads(json.dumps(data))
    data = strip(data)
    hooks = data.setdefault("hooks", {})
    for event, ev in EVENTS.items():
        hooks.setdefault(event, []).append(
            {"hooks": [{"type": "command", "command": command(bin_path, harness, ev), "timeout": TIMEOUT}]}
        )
    return data


def installed(data: dict) -> dict[str, bool]:
    """Which of our events are present, e.g. {"UserPromptSubmit": True, "Stop": False}."""
    return {event: bool(_commands(data, event)) for event in EVENTS}


def load(path: Path, runner: Runner) -> dict:
    text = runner.read(path)
    if not text or not text.strip():
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a JSON object")  # noqa: TRY004 (bad file content)
    return data


def backup_path(path: Path) -> Path:
    """A timestamped sibling that does not exist yet (never overwrites an earlier backup)."""
    base = f"{path.name}.bak-replyline-{time.strftime('%Y%m%d-%H%M%S')}"
    out, n = path.with_name(base), 1
    while out.exists():
        n += 1
        out = path.with_name(f"{base}-{n}")
    return out


def save(path: Path, before: dict, after: dict, runner: Runner) -> bool:
    """Back up then write `after` if it differs from `before`. Returns True when it wrote."""
    if before == after:
        return False
    if runner.exists(path):
        runner.copy(path, backup_path(path))
    runner.write(path, json.dumps(after, indent=2) + "\n")
    return True


def install(harness: str, bin_path: Path, runner: Runner) -> bool:
    path = settings_file(harness)
    before = load(path, runner)
    return save(path, before, add(before, bin_path, harness), runner)


def uninstall(harness: str, runner: Runner) -> bool:
    path = settings_file(harness)
    if not runner.exists(path):
        return False
    before = load(path, runner)
    return save(path, before, strip(before), runner)
