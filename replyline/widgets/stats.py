"""Turn stats for the widget row: context use, cache expiry, duration, model, changed files."""

from __future__ import annotations

from replyline import t3db


def turn_stats(thread: str, turn: str) -> dict:
    facts = t3db.turn_facts(thread, turn)
    return shape(facts) if facts else {}


def shape(facts: dict) -> dict:
    """Pure: raw DB facts -> the JSON the page reads (kept separate so it is easy to test)."""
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
