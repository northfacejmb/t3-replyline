"""`/clear` + hand off: point a fresh session at this thread instead of re-reading a cold cache.

Claude sessions are reset in place (`t3 thread send <thread> /clear --wait`, then the
hand-off text). Other providers get a new thread in the same project.
"""

from __future__ import annotations

import json
import subprocess
import threading

from replyline import paths, t3db

CLIP = 6000  # chars kept from each quoted message


def same_thread_clear(provider: str | None) -> bool:
    """Providers whose session can be reset in place by sending /clear (tested with Claude)."""
    return "claude" in (provider or "").lower()


def _clip(x: str) -> str:
    return x if len(x) <= CLIP else x[:CLIP] + "\n[…cut]"


def _quote(x: str) -> str:
    return "\n".join("> " + line for line in _clip(x).splitlines())


def compose(thread: str, t: dict, asked: str, reply: str) -> dict:
    """Pure: the hand-off message and where it goes."""
    title = t.get("title") or "previous thread"
    sel = t.get("modelSelection") or {}
    provider = sel.get("instanceId") or t.get("providerInstanceId")
    same = same_thread_clear(provider)
    if same:
        parts = [
            "I cleared this session because its prompt cache was cold. Continue the work from here.",
            (
                f"Everything before the /clear is still in this T3 thread ({thread}). "
                "If you need more context, read it with t3_thread_read."
            ),
        ]
    else:
        parts = [
            f'Continue the work from T3 thread {thread} ("{title}").',
            (
                "That thread's prompt cache is cold, so this fresh thread picks it up instead. "
                "If you need more context, read that thread with t3_thread_read."
            ),
        ]
    if t.get("worktreePath"):
        parts.append(f"It worked in {t['worktreePath']}.")
    parts += ["My last message there:", _quote(asked), "Your last reply there:", _quote(reply)]
    return {
        "text": "\n\n".join(parts),
        "title": "↪ " + title,
        "project": t.get("projectId"),
        "provider": provider,
        "model": sel.get("model"),
        "same": same,
    }


def handoff(thread: str, turn: str) -> dict:
    t, asked, reply = t3db.exchange(thread, turn)
    return compose(thread, t, asked, reply) if t else {}


def start_handoff(thread: str, turn: str) -> dict:
    h = handoff(thread, turn)
    if not h.get("project"):
        return {"error": "thread not found"}
    cli = str(paths.t3_cli())
    if h["same"]:

        def run() -> None:
            # /clear first and wait for it, so the hand-off lands in the fresh session
            subprocess.run(
                [cli, "thread", "send", "--wait", thread, "/clear"], capture_output=True, timeout=300, check=False
            )
            subprocess.run(
                [cli, "thread", "send", thread, "-"],
                input=h["text"],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )

        threading.Thread(target=run, daemon=True).start()
        return {"ok": True, "same": True}
    args = [cli, "thread", "start", "--json", "--title", h["title"][:80]]
    if h.get("provider") and h.get("model"):
        args += ["--provider", h["provider"], "--model", h["model"]]
    r = subprocess.run(
        args + [h["project"], "-"], input=h["text"], capture_output=True, text=True, timeout=60, check=False
    )
    if r.returncode != 0:
        return {"error": (r.stderr or r.stdout).strip()[-300:]}
    try:
        return {"ok": True, **json.loads(r.stdout)}
    except ValueError:
        return {"ok": True, "out": r.stdout.strip()[-300:]}
