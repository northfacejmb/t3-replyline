"""Turn stats for the widget row: context use, cache expiry, duration, model, changed files."""

from __future__ import annotations

from replyline import config, t3db


def turn_stats(thread: str, turn: str) -> dict:
    facts = t3db.turn_facts(thread, turn)
    return shape(facts, config.load()["cache"]) if facts else {}


def cache_seconds(value: object, ttl_ms: int | None) -> float | None:
    """A cache setting in seconds: minutes (a number) or a percent of the TTL ("25%").

    None when it is a percent and the TTL is unknown, or when the value is not valid.
    """
    if isinstance(value, str) and value.strip().endswith("%"):
        try:
            pct = float(value.strip()[:-1])
        except ValueError:
            return None
        return pct / 100 * ttl_ms / 1000 if ttl_ms and pct >= 0 else None
    if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
        return None
    return float(value) * 60


def shape(facts: dict, cache_cfg: dict | None = None) -> dict:
    """Pure: raw DB facts -> the JSON the page reads (kept separate so it is easy to test).

    The cache clock exists only when T3 recorded `promptCacheExpiresAt` for the turn. T3 sets it only
    for Claude, from the TTL the API reports for the turn's last request (5 min or 1 h). Codex and other
    providers have no expiry, so the page shows no clock for them.
    """
    out: dict = {}
    run = facts.get("run")
    if run:
        out.update(status=run[0], started=run[1], ended=run[2])
    out["latest"] = bool(facts.get("latest_run") and facts["latest_run"] == facts.get("run_id"))
    p = facts.get("provider_turn")
    if p:
        u = p.get("tokenUsage") or {}
        m = p.get("model")
        out.update(
            used=u.get("usedTokens"),
            max=u.get("maxTokens"),
            out=u.get("outputTokens"),
            cacheExpires=u.get("promptCacheExpiresAt"),
            model=(m.get("model") if isinstance(m, dict) else m),
        )
        if out["cacheExpires"]:
            ttl = u.get("promptCacheTtlMs")
            ttl = ttl if isinstance(ttl, int) and not isinstance(ttl, bool) and ttl > 0 else None
            c = cache_cfg or config.DEFAULTS["cache"]
            out.update(
                cacheTtl=ttl,
                cacheShowAfter=cache_seconds(c.get("showAfterMin"), ttl),  # small row: show after this idle time
                cacheYawn=cache_seconds(c.get("yawnMin"), ttl),  # "expiring" at or below this time left
            )
    files: dict[str, dict] = {}
    for checkpoint in facts.get("files") or []:
        for item in checkpoint or []:
            if isinstance(item, dict) and item.get("path"):
                files[item["path"]] = {
                    "p": item["path"],
                    "k": item.get("kind", ""),
                    "a": item.get("additions", 0),
                    "d": item.get("deletions", 0),
                }
    out["files"] = list(files.values())
    return out
