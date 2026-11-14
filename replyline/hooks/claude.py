"""Claude Code adapter. Registered in ~/.claude/settings.json as `replyline hook claude prompt|stop`.

stdin (UserPromptSubmit): {"session_id", "transcript_path", "cwd", "hook_event_name", "prompt"}
stdout: {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "<text>"}}
The T3 thread id comes from the T3CODE_THREAD_ID environment variable T3 sets for the session.
"""

from __future__ import annotations

import os

HARNESS = "claude"


def thread_id(event: dict) -> str:
    return os.environ.get("T3CODE_THREAD_ID", "")


def context_output(msg: str) -> dict:
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": msg}}
