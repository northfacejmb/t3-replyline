from __future__ import annotations

from typing import ClassVar

import pytest

from replyline.widgets.stats import cache_seconds, shape, turn_stats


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
        assert "cacheTtl" not in out and "cacheYawn" not in out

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


class TestCacheSeconds:
    @pytest.mark.parametrize(
        ("value", "ttl", "want"),
        [
            (15, None, 900.0),
            (2.5, 300_000, 150.0),
            ("25%", 3_600_000, 900.0),
            ("25%", 300_000, 75.0),
            ("25%", None, None),  # percent of an unknown TTL: show nothing
            ("x%", 3_600_000, None),
            ("15", None, None),
            (True, None, None),
            (-1, None, None),
            (None, 3_600_000, None),
        ],
    )
    def test_values(self, value: object, ttl: int | None, want: float | None) -> None:
        assert cache_seconds(value, ttl) == want


class TestCacheClock:
    CFG: ClassVar[dict] = {"showAfterMin": "25%", "yawnMin": "17%"}

    def usage(self, **u: object) -> dict:
        return {"provider_turn": {"tokenUsage": {"usedTokens": 1, "maxTokens": 2, **u}}}

    def test_claude_one_hour(self) -> None:
        out = shape(facts(**self.usage(promptCacheExpiresAt="x", promptCacheTtlMs=3_600_000)), self.CFG)
        assert (out["cacheTtl"], out["cacheShowAfter"]) == (3_600_000, 900.0)
        assert out["cacheYawn"] == pytest.approx(612.0)

    def test_claude_five_minutes_scales_down(self) -> None:
        out = shape(facts(**self.usage(promptCacheExpiresAt="x", promptCacheTtlMs=300_000)), self.CFG)
        assert (out["cacheTtl"], out["cacheShowAfter"]) == (300_000, 75.0)
        assert out["cacheYawn"] == pytest.approx(51.0)

    def test_minutes_are_kept_as_set(self) -> None:
        cfg = {"showAfterMin": 2, "yawnMin": 1}
        out = shape(facts(**self.usage(promptCacheExpiresAt="x", promptCacheTtlMs=300_000)), cfg)
        assert (out["cacheShowAfter"], out["cacheYawn"]) == (120.0, 60.0)

    def test_expiry_without_ttl_keeps_only_minute_settings(self) -> None:
        out = shape(facts(**self.usage(promptCacheExpiresAt="x")), {"showAfterMin": "25%", "yawnMin": 3})
        assert (out["cacheTtl"], out["cacheShowAfter"], out["cacheYawn"]) == (None, None, 180.0)

    def test_ttl_without_expiry_has_no_clock(self) -> None:
        out = shape(facts(**self.usage(promptCacheTtlMs=3_600_000)), self.CFG)
        assert out["cacheExpires"] is None and "cacheTtl" not in out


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

    def test_providers(self, t3) -> None:
        """Claude has a clock with its real TTL; Codex and a provider without cache data have none."""
        claude = t3.add_turn(t3.add_thread("cl"), "a", "b")
        t3.add_provider_turn(claude.run, cache_expires="2026-01-01T01:00:00.000Z", cache_ttl_ms=3_600_000)
        codex = t3.add_turn(t3.add_thread("cx", provider="codex", model="gpt-5-codex"), "a", "b")
        t3.add_provider_turn(codex.run, model={"instanceId": "codex", "model": "gpt-5-codex"})
        other = t3.add_turn(t3.add_thread("cu", provider="cursor", model="auto"), "a", "b")
        t3.add_provider_turn(other.run, used=None, max_tokens=None, out=None, model="auto")

        c = turn_stats(claude.thread, claude.message)
        assert (c["cacheExpires"], c["cacheTtl"], c["cacheShowAfter"]) == ("2026-01-01T01:00:00.000Z", 3_600_000, 900.0)
        for t in (codex, other):
            s = turn_stats(t.thread, t.message)
            assert s["cacheExpires"] is None
            assert not {"cacheTtl", "cacheShowAfter", "cacheYawn"} & set(s)

    def test_cache_settings_from_config(self, t3, write_config) -> None:
        write_config(cache={"showAfterMin": 1, "yawnMin": "50%"})
        turn = t3.add_turn(t3.add_thread("cl"), "a", "b")
        t3.add_provider_turn(turn.run, cache_expires="2026-01-01T00:05:00.000Z", cache_ttl_ms=300_000)
        s = turn_stats(turn.thread, turn.message)
        assert (s["cacheShowAfter"], s["cacheYawn"]) == (60.0, 150.0)
