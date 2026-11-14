from __future__ import annotations

import pytest

from replyline.speech import clean_markdown, sentences, speech_text, timing


class TestCleanMarkdown:
    @pytest.mark.parametrize(
        ("md", "spoken"),
        [
            ("## Heading", "Heading"),
            ("###### Deep", "Deep"),
            ("**bold** and *italic* and ***both***", "bold and italic and both"),
            ("__bold__ text", "bold text"),
            ("[docs](https://example.com/docs) here", "docs here"),
            ("![a diagram](img.png) next", "a diagram next"),
            ("> quoted\n> lines", "quoted\nlines"),
            ("- one\n* two\n+ three", "one\ntwo\nthree"),
            ("1. first\n2. second", "first\nsecond"),
            ("`code` word", "code word"),
        ],
    )
    def test_strips_markup(self, md: str, spoken: str) -> None:
        assert clean_markdown(md) == spoken

    def test_horizontal_rule_removed(self) -> None:
        out = clean_markdown("above\n\n---\n\nbelow")
        assert "-" not in out
        assert out.split() == ["above", "below"]

    def test_fenced_code_omitted(self) -> None:
        out = clean_markdown("before\n```python\nprint(1)\nx = 2\n```\nafter")
        assert "print" not in out
        assert "code omitted" in out
        assert out.startswith("before") and out.endswith("after")

    def test_empty(self) -> None:
        assert clean_markdown("") == ""

    def test_idempotent(self) -> None:
        once = clean_markdown("## Title\n\n**Bold** [link](http://x.y) and `code`\n\n- item")
        assert clean_markdown(once) == once


class TestSpeechText:
    @pytest.mark.parametrize(
        ("md", "spoken"),
        [
            ("Use `parser` now", "Use parser now"),  # short word kept
            ("Edit `src/app/main.py` please", "Edit main.py please"),  # path -> file name
            ("Edit `src/app/` please", "Edit app please"),  # trailing slash
            ("Run `npm test -- --watch` now", "Run npm test -- --watch now"),  # short, no shell symbols: kept
            ("Run `for i in x; do y; done` now", "Run now"),  # shell symbols dropped
            ("Call `a{b}` now", "Call now"),
            ("Use `this_is_a_really_long_identifier_name_that_goes_on_forever` ok", "Use ok"),  # > 40 chars
        ],
    )
    def test_inline_code_rules(self, md: str, spoken: str) -> None:
        assert speech_text(md) == spoken

    @pytest.mark.parametrize(
        "code",
        [
            "https://example.com/a/b",
            "123e4567-e89b-12d3-a456-426614174000",
            "0123456789abcdef0123",
        ],
    )
    def test_inline_code_with_url_uuid_or_hex_dropped(self, code: str) -> None:
        assert speech_text(f"See `{code}` for more") == "See for more"

    def test_url_becomes_a_link(self) -> None:
        assert speech_text("Open https://example.com/path?q=1 now") == "Open a link now"

    def test_uuid_removed(self) -> None:
        out = speech_text("Thread 123e4567-e89b-12d3-a456-426614174000 finished")
        assert out == "Thread finished"

    def test_long_hex_removed_short_kept(self) -> None:
        assert speech_text("commit 0123456789abcdef0123456789abcdef01234567 landed") == "commit landed"
        assert speech_text("sha abc1234 landed") == "sha abc1234 landed"

    def test_empty_parentheses_collapsed(self) -> None:
        assert speech_text("Fixed (`https://x.io/a`) today") == "Fixed today"

    def test_markdown_is_cleaned_too(self) -> None:
        out = speech_text("## Done\n\n- **fast** fix")
        assert out.split() == ["Done", "fast", "fix"]
        assert not any(ch in out for ch in "#*-")

    def test_empty(self) -> None:
        assert speech_text("") == ""


class TestSentences:
    def test_splits_on_terminators(self) -> None:
        assert sentences("One. Two! Three? Four.") == ["One.", "Two!", "Three?", "Four."]

    def test_paragraph_breaks_split(self) -> None:
        assert sentences("First one.\n\nSecond one.") == ["First one.", "Second one."]

    def test_empty(self) -> None:
        assert sentences("") == []
        assert sentences("   \n ") == []

    def test_no_terminator_is_one_sentence(self) -> None:
        assert sentences("just some words") == ["just some words"]

    def test_long_first_sentence_peels_opening_clause(self) -> None:
        text = "After reviewing the whole codebase carefully, I found three problems in the parser. Second one."
        out = sentences(text)
        assert out == [
            "After reviewing the whole codebase carefully,",
            "I found three problems in the parser.",
            "Second one.",
        ]

    def test_short_first_sentence_not_peeled(self) -> None:
        assert sentences("Well, that works. Next.") == ["Well, that works.", "Next."]

    def test_long_first_without_clause_in_window_not_peeled(self) -> None:
        text = "This is a very long sentence without any early punctuation at all until the very end, ok."
        assert sentences(text) == [text]

    def test_only_first_sentence_peeled(self) -> None:
        later = "After reviewing the whole codebase carefully, I found three problems in the parser."
        assert sentences("Short. " + later) == ["Short.", later]

    def test_clause_shorter_than_15_chars_not_peeled(self) -> None:
        text = "Yes, " + "x" * 70 + "."
        assert sentences(text) == [text]


class TestTiming:
    def test_empty(self) -> None:
        assert timing("", []) == []

    def test_offsets_merge_into_sentences(self) -> None:
        tl = [{"t": 0.0, "d": 1.5}, {"t": 1.5, "d": 2.0}]
        assert timing("One. Two.", tl) == [
            {"text": "One.", "p": False, "t": 0.0, "d": 1.5},
            {"text": "Two.", "p": False, "t": 1.5, "d": 2.0},
        ]

    def test_unspoken_sentences_have_no_offsets(self) -> None:
        out = timing("One. Two. Three.", [{"t": 0, "d": 1}])
        assert out[0]["t"] == 0
        assert "t" not in out[1] and "t" not in out[2]

    def test_paragraph_flag(self) -> None:
        out = timing("One.\n\nTwo. Three.\n\nFour.", [])
        assert [c["p"] for c in out] == [False, True, False, True]

    def test_first_sentence_is_never_a_paragraph_start(self) -> None:
        assert timing("\n\nOne.", [])[0]["p"] is False

    def test_peeled_clause_is_not_a_new_paragraph(self) -> None:
        text = "After reviewing the whole codebase carefully, I found three problems in the parser. Next."
        out = timing(text, [])
        assert [c["text"] for c in out][:2] == [
            "After reviewing the whole codebase carefully,",
            "I found three problems in the parser.",
        ]
        assert [c["p"] for c in out] == [False, False, False]

    def test_repeated_sentence_text_advances(self) -> None:
        out = timing("Same.\n\nSame.", [])
        assert [c["p"] for c in out] == [False, True]
