"""Harness hooks. Entry point for the CLI: run(harness, event). Agent C owns this package."""

from __future__ import annotations

HARNESSES = ("claude", "codex")
EVENTS = ("prompt", "stop")


def run(harness: str, event: str) -> None:
    if harness == "claude":
        from replyline.hooks.claude import main
    else:
        raise SystemExit(f"replyline: no hook for {harness!r} yet")
    main(event)
