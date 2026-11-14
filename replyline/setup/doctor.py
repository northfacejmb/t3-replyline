"""`replyline doctor`: is everything wired? Each check is {"name", "ok", "detail"}; ok None = not applicable."""

from __future__ import annotations

import sqlite3
import tomllib
from pathlib import Path

from replyline import config, paths
from replyline.setup import harness, service, tailscale
from replyline.setup.runner import Runner

TOOLS = ("ffmpeg", "ffprobe", "tailscale", "uv")


def key_name(tts_cfg: dict, engine: str | None = None) -> str | None:
    """Secret name of an engine's API key (default: the default voice's engine); None when it needs none.

    `tts.<engine>.key` overrides the engine's own secret name (gateway: "ai-gateway").
    """
    from replyline import tts

    engine = engine or tts.split(tts.default_voice(tts_cfg))[0]
    named = tts.settings(tts_cfg, engine).get("key")
    if named:
        return str(named)
    try:
        return tts.engine_class(engine).secret
    except (ValueError, ImportError):
        return None


def key_names(tts_cfg: dict) -> list[str]:
    """Secret names of every engine that uses a key."""
    from replyline import tts

    return list(dict.fromkeys(n for e in tts.ENGINES if (n := key_name(tts_cfg, e))))


def check(name: str, ok: bool | None, detail: str = "") -> dict:
    return {"name": name, "ok": ok, "detail": detail}


def deps(runner: Runner) -> list[dict]:
    out = []
    for tool in TOOLS:
        where = runner.which(tool)
        out.append(check(f"dep:{tool}", bool(where), where or "not on PATH"))
    t3 = paths.t3_cli()
    out.append(check("dep:t3", runner.exists(t3), str(t3)))
    return out


def t3_db() -> dict:
    db = paths.t3_db()
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
        try:
            n = con.execute("select count(*) from sqlite_master").fetchone()[0]
        finally:
            con.close()
        return check("t3:db", n > 0, str(db))
    except sqlite3.Error as e:
        return check("t3:db", False, f"{db}: {e}")


def codex_hooks_enabled(runner: Runner) -> bool:
    text = runner.read(Path.home() / ".codex" / "config.toml") or ""
    try:
        return tomllib.loads(text).get("features", {}).get("hooks") is True
    except tomllib.TOMLDecodeError:
        return False


def hooks(runner: Runner) -> list[dict]:
    out = []
    for h in ("claude", "codex"):
        f = harness.settings_file(h)
        if not runner.exists(f.parent):
            out.append(check(f"hooks:{h}", None, f"{f.parent} not found"))
            continue
        try:
            got = harness.installed(harness.load(f, runner))
        except ValueError as e:
            out.append(check(f"hooks:{h}", False, str(e)))
            continue
        missing = [e for e, ok in got.items() if not ok]
        if h == "codex" and not missing and not codex_hooks_enabled(runner):
            missing = ["[features] hooks = true in ~/.codex/config.toml"]
        out.append(check(f"hooks:{h}", not missing, f"missing {', '.join(missing)}" if missing else str(f)))
    return out


def tts_check(cfg: dict) -> list[dict]:
    t = cfg.get("tts") or {}
    out = []
    try:
        from replyline import tts

        voice = tts.default_voice(t)
        tts.engine(t).warm()
        out.append(check("tts:engine", True, voice))
    except Exception as e:  # noqa: BLE001 (report any load failure)
        out.append(check("tts:engine", False, f"{t.get('default')}: {e}"))
    name = key_name(t)
    if name:
        from replyline import secrets

        d = secrets.describe(name)
        detail = f"{d.get('store')} {d.get('masked') or ''}".strip() if d.get("set") else "not set"
        out.append(check("tts:key", bool(d.get("set")), detail))
    return out


def run(runner: Runner, quick: bool = False) -> dict:
    cfg = config.load()
    port = int(cfg["server"]["port"])
    checks = deps(runner) + [t3_db()]
    checks.append(check("service", service.running(runner), str(service.service_file())))
    st = runner.http_status(f"http://127.0.0.1:{port}/")
    checks.append(check("server:port", st is not None, f"127.0.0.1:{port} -> {st or 'no answer'}"))
    url = cfg["server"].get("publicUrl") or ""
    if url:
        st = runner.http_status(url)
        checks.append(check("server:publicUrl", st is not None, f"{url} -> {st or 'no answer'}"))
        checks.append(check("tailscale:serve", tailscale.serving(runner, port), f"https:{port}"))
    else:
        checks.append(check("server:publicUrl", False, "server.publicUrl not set (run replyline setup)"))
    checks += hooks(runner)
    if not quick:
        checks += tts_check(cfg)
    return {"ok": all(c["ok"] is not False for c in checks), "checks": checks}


def render(report: dict) -> str:
    mark = {True: "ok ", False: "BAD", None: " - "}
    lines = [f"[{mark[c['ok']]}] {c['name']:<18} {c['detail']}" for c in report["checks"]]
    lines.append("all good" if report["ok"] else "problems found")
    return "\n".join(lines)


def kokoro_files(kokoro_cfg: dict) -> tuple[Path, Path]:
    """Model and voices files for Kokoro settings (tts.kokoro)."""
    d = paths.data_dir()
    return (
        Path(kokoro_cfg.get("model") or d / "kokoro-v1.0.onnx").expanduser(),
        Path(kokoro_cfg.get("voices") or d / "voices-v1.0.bin").expanduser(),
    )
