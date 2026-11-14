"""Read-only access to T3 Code's state database.

Tables (projections of T3's event log):
  orchestration_v2_projection_messages        role, payload.text, payload.creationSource
                                             (mobile|web|server), payload.createdBy (user|agent)
  orchestration_v2_projection_runs            status, requested_at, completed_at, ordinal
  orchestration_v2_projection_provider_turns  node_id = node:run:<urlencoded run_id>:root, payload.tokenUsage
  orchestration_v2_projection_checkpoints     payload.files [{path, kind, additions, deletions}]
  orchestration_v2_projection_provider_threads provider_thread_id ends in native-thread:<provider session id>, thread_id
  orchestration_v2_projection_threads         payload: projectId, modelSelection, worktreePath, title

Messages sent by an agent through the CLI have createdBy=agent; they are not "prompts".
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from urllib.parse import quote

from replyline import paths

MSG = "orchestration_v2_projection_messages"


@contextmanager
def db() -> Iterator[sqlite3.Connection]:
    """Read-only connection that is always closed (sqlite3's own `with` only commits; it leaked fds once)."""
    c = sqlite3.connect(f"file:{paths.t3_db()}?mode=ro", uri=True, timeout=5)
    try:
        yield c
    finally:
        c.close()


def newest_mobile_thread() -> str | None:
    with db() as c:
        row = c.execute(
            f"select thread_id from {MSG} where role = 'user'"
            " and json_extract(payload_json, '$.creationSource') = 'mobile'"
            " order by updated_at desc, message_id desc limit 1"
        ).fetchone()
    return row[0] if row else None


def newest_prompt(thread: str) -> tuple[str, str | None, str | None] | None:
    """(message id, creationSource, text) of the newest prompt a person typed in the thread."""
    with db() as c:
        return c.execute(
            f"select message_id, json_extract(payload_json,'$.creationSource'), json_extract(payload_json,'$.text')"
            f" from {MSG} where thread_id=? and role='user'"
            " and coalesce(json_extract(payload_json,'$.createdBy'),'user')='user'"
            " order by updated_at desc, message_id desc limit 1",
            (thread,),
        ).fetchone()


def thread_for_native(native_id: str) -> str | None:
    """T3 thread that runs the provider's own session/thread id (e.g. a Codex `session_id`)."""
    tail = f"native-thread:{native_id}"
    with db() as c:
        row = c.execute(
            "select thread_id from orchestration_v2_projection_provider_threads"
            " where thread_id is not null and substr(provider_thread_id, -length(?1)) = ?1"
            " order by updated_at desc limit 1",
            (tail,),
        ).fetchone()
    return row[0] if row else None


def latest_user_message(thread: str) -> str | None:
    """Newest user message id of any origin (indexed, cheap to poll)."""
    with db() as c:
        row = c.execute(
            f"select message_id from {MSG} where thread_id = ? and role = 'user'"
            " order by updated_at desc, message_id desc limit 1",
            (thread,),
        ).fetchone()
    return row[0] if row else None


def _thread_rows(c: sqlite3.Connection, thread: str) -> list[tuple]:
    """(message id, role, createdBy, text, run id) for every message, oldest first."""
    return c.execute(
        "select message_id, role, json_extract(payload_json, '$.createdBy'),"
        f" json_extract(payload_json, '$.text'), run_id from {MSG} where thread_id = ?"
        " order by created_at, message_id",
        (thread,),
    ).fetchall()


def _turn_span(rows: list[tuple], turn: str | None, fallback_last: bool = True) -> tuple[int | None, int]:
    """Index of the turn's prompt and of the next prompt (or len(rows))."""
    prompts = [i for i, r in enumerate(rows) if r[1] == "user" and (r[2] or "user") == "user"]
    if turn:
        start = next((i for i in prompts if rows[i][0] == turn), None)
        if start is None and fallback_last and prompts:
            start = prompts[-1]
    else:
        start = prompts[-1] if prompts else None
    if start is None:
        return None, len(rows)
    return start, next((i for i in prompts if i > start), len(rows))


def reply(thread: str, turn: str | None) -> tuple[str | None, str, bool]:
    """(turn id, raw markdown of the replies, finished) for `turn`, or the thread's latest prompt."""
    with db() as c:
        rows = _thread_rows(c, thread)
        start, end = _turn_span(rows, turn, fallback_last=False)
        if start is None:
            return None, "", False
        status = c.execute(
            "select status from orchestration_v2_projection_runs where run_id = ?", (rows[start][4],)
        ).fetchone()
    texts = [r[3] for r in rows[start + 1 : end] if r[1] == "assistant" and r[3] and r[3].strip()]
    finished = end < len(rows) or (status is not None and status[0] != "running")
    return rows[start][0], "\n\n".join(texts), finished


def exchange(thread: str, turn: str) -> tuple[dict | None, str, str]:
    """(thread payload, the prompt text, the last reply text) — for the hand-off message."""
    with db() as c:
        th = c.execute(
            "select payload_json from orchestration_v2_projection_threads where thread_id = ?", (thread,)
        ).fetchone()
        rows = _thread_rows(c, thread)
    if not th:
        return None, "", ""
    start, end = _turn_span(rows, turn)
    asked = (rows[start][3] or "").strip() if start is not None else ""
    lo = start + 1 if start is not None else 0
    replies = [r[3] for r in rows[lo:end] if r[1] == "assistant" and r[3] and r[3].strip()]
    return json.loads(th[0]), asked, replies[-1].strip() if replies else ""


def turn_facts(thread: str, turn: str) -> dict | None:
    """Raw rows for one turn's stats: run, provider turn payload, latest run id, checkpoint files."""
    with db() as c:
        row = c.execute(f"select run_id from {MSG} where message_id = ?", (turn,)).fetchone()
        if not row or not row[0]:
            return None
        run_id = row[0]
        run = c.execute(
            "select status, requested_at, completed_at from orchestration_v2_projection_runs where run_id = ?",
            (run_id,),
        ).fetchone()
        pt = c.execute(
            "select payload_json from orchestration_v2_projection_provider_turns where node_id = ?"
            " order by started_at desc limit 1",
            (f"node:run:{quote(run_id, safe='')}:root",),
        ).fetchone()
        last = c.execute(
            "select run_id from orchestration_v2_projection_runs where thread_id = ? order by ordinal desc limit 1",
            (thread,),
        ).fetchone()
        cps = c.execute(
            "select json_extract(payload_json, '$.files') from orchestration_v2_projection_checkpoints"
            " where run_id = ?",
            (run_id,),
        ).fetchall()
    return {
        "run_id": run_id,
        "run": run,
        "provider_turn": json.loads(pt[0]) if pt else None,
        "latest_run": last[0] if last else None,
        "files": [json.loads(f or "[]") for (f,) in cps],
    }
