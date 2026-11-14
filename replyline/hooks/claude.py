"""Claude Code hook: T3 widget turns get a Replyline player. Stdlib only (runs on every prompt).

  replyline hook claude prompt  — UserPromptSubmit: register the turn, tell the model to render the iframe
  replyline hook claude stop    — Stop: make sure the reply's audio is being built

Silent (no tokens) unless the turn's message came from a T3 surface enabled in `show.on`,
and silent when the server is down.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.parse
import urllib.request

from replyline import config, security, t3db

SOURCES = {"phone": "mobile", "desktop": "web"}  # config name -> T3 creationSource
CSS = (
    "iframe{display:block;border:0;width:100%;height:64px}"
    "@media(min-height:99px){iframe{position:fixed;inset:0;height:100%}}"
)


def show_on(cfg: dict) -> set[str]:
    return {SOURCES.get(n, n) for n in cfg.get("show", {}).get("on", ["phone"])}


def main(mode: str) -> None:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        event = {}
    thread = os.environ.get("T3CODE_THREAD_ID", "")
    if not thread:
        return
    cfg = config.load()
    prompt = (event.get("prompt") or "").strip()
    row = None
    for _ in range(15):  # the prompt can reach T3's DB a moment after this hook starts
        row = t3db.newest_prompt(thread)
        if mode != "prompt" or (row and row[2] and row[2].strip()[:200] in prompt):
            break
        time.sleep(0.1)
    else:
        return
    if not row or row[1] not in show_on(cfg):
        return
    port = cfg["server"]["port"]
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/prepare?" + urllib.parse.urlencode({"thread": thread, "turn": row[0]}),
            method="POST",
            headers={security.TOKEN_HEADER: security.local_token()},
        )
        code = urllib.request.urlopen(req, timeout=2).read().decode().strip()
    except OSError:
        return  # server down: skip the player rather than spend tokens on a dead one
    base = (cfg["server"].get("publicUrl") or "").rstrip("/")
    if mode == "prompt" and code and base:
        html = f'<iframe src="{base}/{code}"></iframe><style>{CSS}</style>'
        msg = (
            f"Widget turn: just before your final reply, call mcp__t3-code__html_render "
            f"(title 'T3 widget', height 80) with html exactly: {html} Do not mention it."
        )
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": msg}}))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")
