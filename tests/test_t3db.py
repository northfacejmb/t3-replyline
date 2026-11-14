from __future__ import annotations

import sqlite3

import pytest

from replyline import t3db
from tests.conftest import T3DB

# Ids as T3 really writes them: thread ids may hold ':' and '%3A'; run ids nest urlencoded ids.
ODD_THREAD = "thread:import%3AclaudeAgent%3A60378d7d"
ODD_RUN = "run:thread:import%3AclaudeAgent%3A60378d7d:ordinal:1"


class TestNewestMobileThread:
    def test_none_when_empty(self, t3: T3DB) -> None:
        assert t3db.newest_mobile_thread() is None

    def test_picks_newest_mobile_and_ignores_web(self, t3: T3DB) -> None:
        t3.add_prompt("old-mobile", source="mobile")
        t3.add_prompt("desktop", source="web")
        assert t3db.newest_mobile_thread() == "old-mobile"
        t3.add_prompt("new-mobile", source="mobile")
        t3.add_prompt("desktop", source="web")
        assert t3db.newest_mobile_thread() == "new-mobile"

    def test_assistant_messages_do_not_count(self, t3: T3DB) -> None:
        t3.add_reply("t", "hi")
        assert t3db.newest_mobile_thread() is None


class TestNewestPrompt:
    def test_none_for_unknown_thread(self, t3: T3DB) -> None:
        assert t3db.newest_prompt("nope") is None

    def test_ignores_agent_created_messages(self, t3: T3DB) -> None:
        mid = t3.add_prompt("t", "typed by me", source="mobile")
        t3.add_prompt("t", "sent by an agent over the CLI", source="server", created_by="agent")
        assert t3db.newest_prompt("t") == (mid, "mobile", "typed by me")

    def test_missing_created_by_counts_as_user(self, t3: T3DB) -> None:
        mid = t3.add_prompt("t", "old row", source="web", created_by=None)
        assert t3db.newest_prompt("t") == (mid, "web", "old row")

    def test_only_agent_messages_gives_none(self, t3: T3DB) -> None:
        t3.add_prompt("t", "x", created_by="agent")
        assert t3db.newest_prompt("t") is None

    def test_odd_thread_id(self, t3: T3DB) -> None:
        mid = t3.add_prompt(ODD_THREAD, "hello")
        found = t3db.newest_prompt(ODD_THREAD)
        assert found is not None and found[0] == mid


class TestLatestUserMessage:
    def test_counts_agent_messages_too(self, t3: T3DB) -> None:
        t3.add_prompt("t", "mine")
        agent = t3.add_prompt("t", "agent", created_by="agent")
        assert t3db.latest_user_message("t") == agent

    def test_none_when_empty(self, t3: T3DB) -> None:
        assert t3db.latest_user_message("t") is None


class TestReply:
    def test_unknown_thread(self, t3: T3DB) -> None:
        assert t3db.reply("nope", None) == (None, "", False)

    def test_latest_turn_when_none_given(self, t3: T3DB) -> None:
        t3.add_turn("t", "q1", "a1")
        t2 = t3.add_turn("t", "q2", ["a2 part one", "a2 part two"])
        assert t3db.reply("t", None) == (t2.message, "a2 part one\n\na2 part two", True)

    def test_specific_older_turn(self, t3: T3DB) -> None:
        t1 = t3.add_turn("t", "q1", "a1")
        t3.add_turn("t", "q2", "a2")
        assert t3db.reply("t", t1.message) == (t1.message, "a1", True)

    def test_unknown_turn_is_not_found(self, t3: T3DB) -> None:
        t3.add_turn("t", "q", "a")
        assert t3db.reply("t", "missing") == (None, "", False)

    def test_running_run_is_unfinished(self, t3: T3DB) -> None:
        turn = t3.add_turn("t", "q", "partial", status="running")
        assert t3db.reply("t", turn.message) == (turn.message, "partial", False)

    @pytest.mark.parametrize("status", ["completed", "failed", "cancelled", "interrupted"])
    def test_terminal_statuses_are_finished(self, t3: T3DB, status: str) -> None:
        turn = t3.add_turn("t", "q", "a", status=status)
        assert t3db.reply("t", turn.message)[2] is True

    def test_running_but_followed_by_new_prompt_is_finished(self, t3: T3DB) -> None:
        old = t3.add_turn("t", "q1", "a1", status="running")
        t3.add_turn("t", "q2", "a2", status="running")
        assert t3db.reply("t", old.message)[2] is True

    def test_prompt_without_a_run_is_unfinished(self, t3: T3DB) -> None:
        mid = t3.add_prompt("t", "q")
        assert t3db.reply("t", mid) == (mid, "", False)

    def test_blank_assistant_messages_skipped(self, t3: T3DB) -> None:
        turn = t3.add_turn("t", "q", ["real", "   ", ""])
        assert t3db.reply("t", turn.message)[1] == "real"

    def test_agent_created_message_is_not_a_turn_boundary(self, t3: T3DB) -> None:
        turn = t3.add_turn("t", "q", "first", status="running")
        t3.add_prompt("t", "agent note", created_by="agent", source="server")
        t3.add_reply("t", "second", run=turn.run)
        _, text, finished = t3db.reply("t", turn.message)
        assert text == "first\n\nsecond"
        assert finished is False
        assert t3db.reply("t", None)[0] == turn.message

    def test_odd_ids(self, t3: T3DB) -> None:
        t3.add_thread(ODD_THREAD)
        turn = t3.add_turn(ODD_THREAD, "q", "answer", run=ODD_RUN)
        assert t3db.reply(ODD_THREAD, None) == (turn.message, "answer", True)


class TestExchange:
    def test_missing_thread(self, t3: T3DB) -> None:
        assert t3db.exchange("nope", "m") == (None, "", "")

    def test_returns_thread_prompt_and_last_reply(self, t3: T3DB) -> None:
        t3.add_thread("t", title="My title", worktree="/w")
        t3.add_turn("t", "older question", "older answer")
        turn = t3.add_turn("t", "  the question  ", ["draft", "  final answer  "])
        payload, asked, reply = t3db.exchange("t", turn.message)
        assert payload is not None and payload["title"] == "My title" and payload["worktreePath"] == "/w"
        assert (asked, reply) == ("the question", "final answer")

    def test_unknown_turn_falls_back_to_latest(self, t3: T3DB) -> None:
        t3.add_thread("t")
        t3.add_turn("t", "q1", "a1")
        t3.add_turn("t", "q2", "a2")
        _, asked, reply = t3db.exchange("t", "missing")
        assert (asked, reply) == ("q2", "a2")

    def test_thread_without_messages(self, t3: T3DB) -> None:
        t3.add_thread("t")
        payload, asked, reply = t3db.exchange("t", "m")
        assert payload is not None and (asked, reply) == ("", "")


class TestTurnFacts:
    def test_unknown_message(self, t3: T3DB) -> None:
        assert t3db.turn_facts("t", "missing") is None

    def test_prompt_without_run(self, t3: T3DB) -> None:
        mid = t3.add_prompt("t", "q")
        assert t3db.turn_facts("t", mid) is None

    def test_collects_run_tokens_and_files(self, t3: T3DB) -> None:
        turn = t3.add_turn("t", "q", "a")
        t3.add_provider_turn(
            turn.run, used=10, max_tokens=100, out=5, model={"instanceId": "claudeAgent", "model": "m"}
        )
        t3.add_checkpoint(turn.run, [{"path": "a.py", "kind": "added", "additions": 1, "deletions": 0}])
        t3.add_checkpoint(turn.run, [{"path": "b.py", "kind": "modified", "additions": 2, "deletions": 1}])
        f = t3db.turn_facts("t", turn.message)
        assert f is not None
        assert f["run_id"] == turn.run
        assert f["run"][0] == "completed"
        assert f["provider_turn"]["tokenUsage"] == {"usedTokens": 10, "maxTokens": 100, "outputTokens": 5}
        assert f["latest_run"] == turn.run
        assert sorted(x[0]["path"] for x in f["files"]) == ["a.py", "b.py"]

    def test_latest_run_is_highest_ordinal(self, t3: T3DB) -> None:
        first = t3.add_turn("t", "q1", "a1")
        second = t3.add_turn("t", "q2", "a2")
        f = t3db.turn_facts("t", first.message)
        assert f is not None and f["latest_run"] == second.run

    def test_no_provider_turn_no_files(self, t3: T3DB) -> None:
        turn = t3.add_turn("t", "q", "a")
        f = t3db.turn_facts("t", turn.message)
        assert f is not None and f["provider_turn"] is None and f["files"] == []

    def test_provider_turn_found_for_odd_run_ids(self, t3: T3DB) -> None:
        """node_id = node:run:<urlencoded run id>:root, so ':' and '%' in the run id must round-trip."""
        t3.add_thread(ODD_THREAD)
        turn = t3.add_turn(ODD_THREAD, "q", "a", run=ODD_RUN)
        t3.add_provider_turn(ODD_RUN, used=77)
        f = t3db.turn_facts(ODD_THREAD, turn.message)
        assert f is not None and f["provider_turn"]["tokenUsage"]["usedTokens"] == 77

    def test_other_runs_provider_turn_not_mixed_in(self, t3: T3DB) -> None:
        a = t3.add_turn("t", "q1", "a1")
        b = t3.add_turn("t", "q2", "a2")
        t3.add_provider_turn(a.run, used=1)
        t3.add_provider_turn(b.run, used=2)
        f = t3db.turn_facts("t", a.message)
        assert f is not None and f["provider_turn"]["tokenUsage"]["usedTokens"] == 1


class TestConnection:
    def test_db_is_read_only_and_closed(self, t3: T3DB) -> None:
        with t3db.db() as c, pytest.raises(sqlite3.OperationalError):
            c.execute("create table x (a)")
        with pytest.raises(sqlite3.ProgrammingError):
            c.execute("select 1")  # closed after the with block
