"""Harness hooks. Entry point for the CLI: run(harness, event). Agent C owns this package."""

from __future__ import annotations

HARNESSES = ("claude", "codex")
EVENTS = ("prompt", "stop")


def run(harness: str, event: str) -> None:
    if harness == "claude":
        from replyline.hooks import claude as adapter
    elif harness == "codex":
        from replyline.hooks import codex as adapter
    else:
        raise SystemExit(f"replyline: no hook for {harness!r} yet")
    from replyline.hooks.core import main

    main(adapter, event)
