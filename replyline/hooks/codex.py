"""Codex adapter. Registered in ~/.codex/hooks.json as `replyline hook codex prompt|stop`
(events UserPromptSubmit and Stop; Codex must trust the hook, see [hooks.state] in config.toml).

Contract, read from the hook JSON schemas embedded in the installed Codex CLI (codex-cli 0.167). A live
Codex turn was not possible on the dev machine (ChatGPT login expired), so this is verified against
schema-faithful payloads only (tests/test_hooks_codex.py):

stdin, UserPromptSubmit: {"hook_event_name": "UserPromptSubmit", "session_id", "turn_id", "cwd",
  "model", "permission_mode", "transcript_path", "prompt"}
stdin, Stop: {"hook_event_name": "Stop", "session_id", "turn_id", "cwd", "model", "permission_mode",
  "transcript_path", "stop_hook_active", "last_assistant_message"}
stdout, UserPromptSubmit: {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
  "additionalContext": "<text>"}} - the same JSON as Claude Code. Stop needs no output.

Finding the T3 thread: T3 starts one `codex app-server` for many threads, so it does NOT set
T3CODE_THREAD_ID in the process environment. It sets it per thread through the config key
`shell_environment_policy.set.T3CODE_THREAD_ID`, which Codex applies to shell tool commands
(not for hook processes, per T3's own comment). So: use the env var when present, else map Codex's `session_id` to the T3 thread through T3's DB
(provider_threads.provider_thread_id ends in `native-thread:<session_id>`).
"""

from __future__ import annotations

import os

from replyline import t3db
from replyline.hooks import claude

HARNESS = "codex"

context_output = claude.context_output  # same JSON shape


def thread_id(event: dict) -> str:
    env = os.environ.get("T3CODE_THREAD_ID", "")
    if env or not event.get("session_id"):
        return env
    return t3db.thread_for_native(str(event["session_id"])) or ""
