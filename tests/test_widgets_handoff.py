from __future__ import annotations

import pytest

from replyline.widgets import handoff as h
from replyline.widgets.handoff import CLIP, compose, same_thread_clear

THREAD = "thread-1"


def claude(**kw: object) -> dict:
    return {
        "title": "Fix the parser",
        "projectId": "proj-1",
        "modelSelection": {"instanceId": "claudeAgent", "model": "claude-opus-4-7"},
        **kw,
    }


def codex(**kw: object) -> dict:
    return {
        "title": "Fix the parser",
        "projectId": "proj-1",
        "modelSelection": {"instanceId": "codex", "model": "gpt-5-codex"},
        **kw,
    }


class TestSameThreadClear:
    @pytest.mark.parametrize(
        ("provider", "expected"),
        [("claudeAgent", True), ("Claude-Work", True), ("codex", False), ("", False), (None, False)],
    )
    def test_only_claude(self, provider: str | None, expected: bool) -> None:
        assert same_thread_clear(provider) is expected


class TestCompose:
    def test_claude_resets_same_thread(self) -> None:
        m = compose(THREAD, claude(), "fix it", "fixed")
        assert m["same"] is True
        assert m["provider"] == "claudeAgent" and m["model"] == "claude-opus-4-7"
        assert m["project"] == "proj-1"
        assert m["title"] == "↪ Fix the parser"
        assert "I cleared this session" in m["text"]
        assert f"({THREAD})" in m["text"]
        assert "t3_thread_read" in m["text"]
        assert "fresh thread" not in m["text"]

    def test_other_provider_starts_new_thread(self) -> None:
        m = compose(THREAD, codex(), "fix it", "fixed")
        assert m["same"] is False
        assert m["provider"] == "codex" and m["model"] == "gpt-5-codex"
        assert f'Continue the work from T3 thread {THREAD} ("Fix the parser").' in m["text"]
        assert "fresh thread" in m["text"]
        assert "t3_thread_read" in m["text"]
        assert "cleared" not in m["text"]

    def test_provider_falls_back_to_providerInstanceId(self) -> None:
        m = compose(THREAD, {"projectId": "p", "providerInstanceId": "claudeAgent"}, "a", "b")
        assert m["provider"] == "claudeAgent" and m["same"] is True
        assert m["model"] is None

    def test_missing_title(self) -> None:
        m = compose(THREAD, {"projectId": "p"}, "a", "b")
        assert m["title"] == "↪ previous thread"
        assert m["provider"] is None and m["same"] is False

    def test_worktree_line_only_when_present(self) -> None:
        with_wt = compose(THREAD, claude(worktreePath="/work/tree"), "a", "b")["text"]
        without = compose(THREAD, claude(), "a", "b")["text"]
        assert "It worked in /work/tree." in with_wt
        assert "It worked in" not in without

    def test_sections_in_order(self) -> None:
        text = compose(THREAD, claude(), "my question", "your answer")["text"]
        assert (
            text.index("My last message there:")
            < text.index("> my question")
            < text.index("Your last reply there:")
            < text.index("> your answer")
        )

    def test_multiline_quoted_blank_lines_kept(self) -> None:
        text = compose(THREAD, claude(), "line1\n\nline3", "r")["text"]
        assert "> line1\n> \n> line3" in text

    def test_short_message_not_clipped(self) -> None:
        text = compose(THREAD, claude(), "x" * CLIP, "y")["text"]
        assert "[…cut]" not in text
        assert "> " + "x" * CLIP in text

    def test_long_message_clipped_at_6000(self) -> None:
        assert CLIP == 6000
        text = compose(THREAD, claude(), "q", "z" * 9000)["text"]
        assert "z" * CLIP in text and "z" * (CLIP + 1) not in text
        assert text.endswith("> " + "z" * CLIP + "\n> […cut]")

    def test_each_message_clipped_independently(self) -> None:
        text = compose(THREAD, claude(), "a" * 7000, "b" * 7000)["text"]
        assert text.count("[…cut]") == 2

    def test_empty_messages(self) -> None:
        text = compose(THREAD, claude(), "", "")["text"]
        assert "My last message there:" in text and "Your last reply there:" in text


class TestHandoffFromDatabase:
    def test_handoff_reads_prompt_and_last_reply(self, t3) -> None:
        t3.add_thread(THREAD, worktree="/w")
        turn = t3.add_turn(THREAD, "please fix", ["first reply", "final reply"])
        m = h.handoff(THREAD, turn.message)
        assert "> please fix" in m["text"] and "> final reply" in m["text"] and "first reply" not in m["text"]
        assert "It worked in /w." in m["text"]

    def test_unknown_thread_is_empty(self, t3) -> None:
        assert h.handoff("nope", "m") == {}
        assert h.start_handoff("nope", "m") == {"error": "thread not found"}
