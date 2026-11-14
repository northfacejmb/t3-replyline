"""Run the DB readers and widgets against a COPY of the real T3 database. Output never echoes message text."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from replyline import audio, paths, t3db
from replyline.speech import sentences
from replyline.widgets import handoff, stats

REAL_DB = Path.home() / ".t3" / "userdata" / "statev2.sqlite"

pytestmark = [
    pytest.mark.smoke,
    pytest.mark.skipif(not REAL_DB.exists(), reason=f"{REAL_DB} not found"),
]


@pytest.fixture(scope="session")
def snapshot(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One consistent copy per run via the sqlite3 backup API (safe while T3 writes; the original is opened read-only)."""
    out = tmp_path_factory.mktemp("t3-copy") / "statev2.sqlite"
    src = sqlite3.connect(f"file:{REAL_DB}?mode=ro", uri=True, timeout=10)
    dst = sqlite3.connect(out)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return out


@pytest.fixture
def real_copy(snapshot: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("REPLYLINE_T3_DB", str(snapshot))
    assert paths.t3_db() == snapshot != REAL_DB
    return snapshot


def test_newest_mobile_thread_end_to_end(real_copy: Path) -> None:
    thread = t3db.newest_mobile_thread()
    if thread is None:
        pytest.skip("no mobile prompt in this database")

    prompt = t3db.newest_prompt(thread)
    assert prompt is not None
    turn, _source, text = prompt
    assert isinstance(turn, str) and turn
    assert isinstance(text, str)
    assert t3db.latest_user_message(thread) is not None

    tid, md, finished = t3db.reply(thread, None)
    assert tid is not None
    assert isinstance(md, str) and isinstance(finished, bool)
    spoken = audio.reply_state(thread, tid)[1]
    assert isinstance(spoken, str)
    assert all(isinstance(s, str) and s for s in sentences(spoken))

    th, asked, reply = t3db.exchange(thread, tid)
    assert th is not None and th.get("projectId")
    assert isinstance(asked, str) and isinstance(reply, str)

    facts = t3db.turn_facts(thread, tid)
    if facts is not None:  # a prompt that never got a run has no facts
        s = stats.shape(facts)
        assert isinstance(s["latest"], bool) and isinstance(s["files"], list)
        for f in s["files"]:
            assert set(f) == {"p", "k", "a", "d"}
        used, mx = s.get("used"), s.get("max")
        if used is not None and mx:
            assert 0 <= used and mx > 0
        assert stats.turn_stats(thread, tid) == s

    h = handoff.handoff(thread, tid)
    assert h["text"].strip() and h["project"] == th["projectId"]
    assert h["same"] is handoff.same_thread_clear(h["provider"])
    assert h["title"].startswith("↪ ")


def test_every_recent_thread_reads_without_error(real_copy: Path) -> None:
    """Readers must cope with whatever shapes real rows have (imported sessions, subagents, odd ids)."""
    with t3db.db() as c:
        threads = [
            r[0]
            for r in c.execute(
                f"select thread_id from {t3db.MSG} group by thread_id order by max(updated_at) desc limit 40"
            )
        ]
    assert threads
    for thread in threads:
        tid, _, _ = t3db.reply(thread, None)
        t3db.latest_user_message(thread)
        t3db.newest_prompt(thread)
        if tid:
            t3db.exchange(thread, tid)
            facts = t3db.turn_facts(thread, tid)
            if facts:
                stats.shape(facts)
