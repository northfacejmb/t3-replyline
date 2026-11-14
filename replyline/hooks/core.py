"""Shared hook core. Stdlib only: it runs on every prompt of every T3 thread.

An adapter (claude.py, codex.py) is a module with:
  HARNESS                      name, e.g. "claude"
  thread_id(event) -> str      the T3 thread this hook fired in ("" when unknown)
  context_output(msg) -> dict  the harness's "additional context" JSON for the prompt event

Flow: prompt event -> find the thread -> match the typed prompt in T3's DB (retry <= 1.5 s, the
row can land after the hook starts) -> honor `show.on` -> POST /prepare to the local server ->
print the adapter's additional context (the instruction to call html_render with the iframe).
Stop event -> same, but without matching or output: it only makes sure the audio is being built.
Silent (no output, exit 0) when there is no thread, the turn is not from a widget surface, the
server is down, or anything at all goes wrong.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.parse
import urllib.request
from types import ModuleType

from replyline import config, security, t3db

SOURCES = {"phone": "mobile", "desktop": "web"}  # config name -> T3 creationSource
CSS = (
    "iframe{display:block;border:0;width:100%;height:64px}"
    "@media(min-height:99px){iframe{position:fixed;inset:0;height:100%}}"
)
MATCH_CHARS = 200  # leading chars of the stored prompt that must appear in the event prompt
MATCH_WAIT = 1.5  # seconds to wait for the prompt to reach T3's DB
MATCH_POLL = 0.1
PREPARE_TIMEOUT = 2


def show_on(cfg: dict) -> set[str]:
    return {SOURCES.get(n, n) for n in cfg.get("show", {}).get("on", ["phone"])}


def find_prompt(thread: str, prompt: str | None) -> tuple[str, str | None, str | None] | None:
    """The newest typed prompt in the thread; with `prompt`, only one that matches it."""
    deadline = time.monotonic() + MATCH_WAIT
    while True:
        row = t3db.newest_prompt(thread)
        if prompt is None or (row and row[2] and row[2].strip()[:MATCH_CHARS] in prompt):
            return row
        if time.monotonic() >= deadline:
            return None
        time.sleep(MATCH_POLL)


def prepare(cfg: dict, thread: str, turn: str) -> str | None:
    """POST /prepare to the local server: the turn's code, or None when the server is down."""
    query = urllib.parse.urlencode({"thread": thread, "turn": turn})
    req = urllib.request.Request(
        f"http://127.0.0.1:{cfg['server']['port']}/prepare?{query}",
        method="POST",
        headers={security.TOKEN_HEADER: security.local_token()},
    )
    try:
        return urllib.request.urlopen(req, timeout=PREPARE_TIMEOUT).read().decode().strip()
    except OSError:
        return None


def instruction(base: str, code: str) -> str:
    html = f'<iframe src="{base}/{code}"></iframe><style>{CSS}</style>'
    return (
        f"Widget turn: just before your final reply, call mcp__t3-code__html_render "
        f"(title 'T3 widget', height 80) with html exactly: {html} Do not mention it."
    )


def handle(adapter: ModuleType, mode: str, event: dict) -> dict | None:
    """The JSON to print for this event, or None for silence."""
    thread = adapter.thread_id(event)
    if not thread:
        return None
    cfg = config.load()
    prompt = (event.get("prompt") or "").strip()
    row = find_prompt(thread, prompt if mode == "prompt" else None)
    if not row or row[1] not in show_on(cfg):
        return None
    code = prepare(cfg, thread, row[0])
    base = (cfg["server"].get("publicUrl") or "").rstrip("/")
    if mode == "prompt" and code and base:
        return adapter.context_output(instruction(base, code))
    return None


def main(adapter: ModuleType, mode: str) -> None:
    try:
        try:
            event = json.load(sys.stdin)
        except ValueError:
            event = {}
        out = handle(adapter, mode, event if isinstance(event, dict) else {})
        if out:
            print(json.dumps(out))
    except Exception:  # noqa: BLE001  a hook must never break the harness
        return
