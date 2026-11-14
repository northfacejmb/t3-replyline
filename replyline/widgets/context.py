"""Context ring thresholds (config `context.yellow` and `context.red`): parse, compare, validate.

A threshold is a token count (200000, "200k", "1.5m") or a percent of the model's window ("60%").
"""

from __future__ import annotations

KEYS = ("yellow", "red")
MAX_TOKENS = 10_000_000


def parse(value: object) -> int | str:
    """Normalized threshold: int tokens or "<n>%". Raises ValueError on anything else."""
    s = str(value).strip().lower().replace(",", "").replace("_", "")
    if s.endswith("%"):
        pct = float(s[:-1])
        if not 0 < pct <= 100:
            raise ValueError("percent must be above 0 and at most 100")
        return f"{pct:g}%"
    mult = {"k": 1_000, "m": 1_000_000}.get(s[-1:], 1)
    n = float(s[:-1] if mult > 1 else s) * mult
    if not 0 < n <= MAX_TOKENS or n != int(n):
        raise ValueError(f"tokens must be a whole number from 1 to {MAX_TOKENS}")
    return int(n)


def tokens(value: int | str, window: int | None) -> float | None:
    """Threshold in tokens; None for a percent when the model window is unknown."""
    if isinstance(value, str):
        return float(value[:-1]) / 100 * window if window else None
    return float(value)


def below(yellow: int | str, red: int | str, window: int | None) -> bool:
    """yellow < red. Same units compare directly; mixed units need the window. Raises ValueError if unknown."""
    if isinstance(yellow, str) == isinstance(red, str):
        num = (lambda v: float(v[:-1])) if isinstance(yellow, str) else float
        return num(yellow) < num(red)
    ty, tr = tokens(yellow, window), tokens(red, window)
    if ty is None or tr is None:
        raise ValueError("cannot compare tokens with a percent: the model window is unknown")
    return ty < tr


def patch(params: dict[str, str], current: dict, window: int | None) -> dict:
    """The validated `context` patch for a widget request. Only `yellow` and `red`; raises ValueError."""
    extra = set(params) - set(KEYS)
    if extra or not params:
        raise ValueError("only yellow and red can be set")
    out = {k: parse(v) for k, v in params.items()}
    yellow = out["yellow"] if "yellow" in out else parse(current.get("yellow"))
    red = out["red"] if "red" in out else parse(current.get("red"))
    if not below(yellow, red, window):
        raise ValueError("yellow must be below red")
    return out
