from __future__ import annotations

from replyline.widgets.stats import shape, turn_stats


def facts(**kw: object) -> dict:
    base: dict = {
        "run_id": "r1",
        "run": ("completed", "t0", "t1"),
        "latest_run": "r1",
        "provider_turn": None,
        "files": [],
    }
    return {**base, **kw}


class TestShape:
    def test_run_timing_and_status(self) -> None:
        out = shape(facts())
        assert (out["status"], out["started"], out["ended"]) == ("completed", "t0", "t1")

    def test_empty_facts(self) -> None:
        assert shape({}) == {"latest": False, "files": []}

    def test_context_and_cache(self) -> None:
        p = {
            "model": "claude-opus-4-7",
            "tokenUsage": {
                "usedTokens": 120000,
                "maxTokens": 200000,
                "outputTokens": 900,
                "promptCacheExpiresAt": "2026-01-01T01:00:00Z",
            },
        }
        out = shape(facts(provider_turn=p))
        assert (out["used"], out["max"], out["out"]) == (120000, 200000, 900)
        assert out["cacheExpires"] == "2026-01-01T01:00:00Z"
        assert out["model"] == "claude-opus-4-7"

    def test_model_as_object(self) -> None:
        out = shape(facts(provider_turn={"model": {"instanceId": "codex", "model": "gpt-5-codex"}}))
        assert out["model"] == "gpt-5-codex"

    def test_provider_turn_without_usage(self) -> None:
        out = shape(facts(provider_turn={"tokenUsage": {}}))
        assert out["used"] is None and out["max"] is None and out["cacheExpires"] is None

    def test_no_provider_turn_has_no_token_fields(self) -> None:
        out = shape(facts())
        assert "used" not in out and "model" not in out

    def test_latest_flag(self) -> None:
        assert shape(facts())["latest"] is True
        assert shape(facts(latest_run="r2"))["latest"] is False
        assert shape(facts(latest_run=None))["latest"] is False
        assert shape(facts(run_id=None, latest_run=None))["latest"] is False

    def test_files_deduped_by_path_last_wins(self) -> None:
        cp1 = [
            {"path": "a.py", "kind": "added", "additions": 1, "deletions": 0},
            {"path": "b.py", "kind": "modified", "additions": 2, "deletions": 2},
        ]
        cp2 = [{"path": "a.py", "kind": "modified", "additions": 5, "deletions": 3}]
        out = shape(facts(files=[cp1, cp2]))
        assert out["files"] == [
            {"p": "a.py", "k": "modified", "a": 5, "d": 3},
            {"p": "b.py", "k": "modified", "a": 2, "d": 2},
        ]

    def test_file_defaults_and_junk_skipped(self) -> None:
        out = shape(facts(files=[None, [{"path": "x"}, {"kind": "added"}, "nope", None]]))
        assert out["files"] == [{"p": "x", "k": "", "a": 0, "d": 0}]


class TestTurnStats:
    def test_unknown_turn_is_empty(self, t3) -> None:
        t3.add_thread("t")
        assert turn_stats("t", "missing") == {}

    def test_from_database(self, t3, scenario) -> None:
        out = turn_stats(scenario.thread, scenario.message)
        assert out["status"] == "completed"
        assert out["used"] == 120_000 and out["max"] == 200_000
        assert out["latest"] is True
        assert out["files"] == [{"p": "a.py", "k": "modified", "a": 3, "d": 1}]

    def test_older_turn_is_not_latest(self, t3, scenario) -> None:
        t3.add_turn(scenario.thread, "next one", "ok")
        assert turn_stats(scenario.thread, scenario.message)["latest"] is False
