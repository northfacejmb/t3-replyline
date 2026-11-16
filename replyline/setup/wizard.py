"""`replyline setup` and `replyline uninstall`.

Answers come from flags first, then a prompt (TTY only), then a default. With no TTY or --yes,
a question that has no safe default stops with an error naming the flag to pass.
"""

from __future__ import annotations

import argparse
import shlex
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from replyline import config, paths, tts
from replyline.setup import configedit, doctor, harness, machines, remote, service, tailscale, tui
from replyline.setup.runner import Runner

KOKORO_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
REPO = Path(__file__).resolve().parents[2]


class SetupError(Exception):
    pass


def default_bin() -> Path:
    """The `replyline` next to this interpreter (<repo>/.venv/bin/replyline under `uv run`)."""
    return Path(sys.prefix) / "bin" / "replyline"


def add_setup_args(p: argparse.ArgumentParser) -> None:
    b = argparse.BooleanOptionalAction
    p.add_argument("-y", "--yes", action="store_true", help="no questions: flags, then defaults")
    p.add_argument("--dry-run", action="store_true", help="print planned changes, change nothing")
    p.add_argument("--skip-deps", action="store_true", help="continue when ffmpeg/ffprobe are missing")
    p.add_argument("--engine", help="TTS engine of the default voice (default: config, else kokoro)")
    p.add_argument("--voice", help="voice name within the engine (default: config, else bm_fable)")
    p.add_argument("--speed", type=float, help="speech speed, tts.<engine>.speed (default: config, else 1.0)")
    p.add_argument("--kokoro-model", help="existing kokoro-v1.0.onnx to use instead of downloading")
    p.add_argument("--kokoro-voices", help="existing voices-v1.0.bin to use instead of downloading")
    p.add_argument("--download-models", action=b, default=None, help="download missing Kokoro model files")
    p.add_argument("--key-ref", help="API key reference for paid engines: env:NAME | op://... | cmd:...")
    p.add_argument("--key-env", help="API key from this environment variable (same as --key-ref env:NAME)")
    p.add_argument("--key-name", help="secret name for the key (default: the engine's, e.g. ai-gateway)")
    p.add_argument("--key-test", action=b, default=True, help="make one TTS call after storing the key")
    p.add_argument("--port", type=int, help="local server port (default: config, else 5188)")
    p.add_argument("--tailscale", action=b, default=None, help="serve the port over Tailscale https")
    p.add_argument("--public-url", help="URL the phone loads (default: detected MagicDNS https URL)")
    p.add_argument("--service", action=b, default=None, help="install the launchd/systemd service")
    p.add_argument("--claude", action=b, default=None, help="install Claude Code hooks")
    p.add_argument("--codex", action=b, default=None, help="install Codex hooks")
    p.add_argument("--bin", type=Path, help="replyline executable for service and hooks")
    p.add_argument("--host", action="append", default=[], help="install on this SSH host instead (repeatable)")
    p.add_argument("--machines", action="store_true", help="skip local setup; pick other machines to install on")
    p.add_argument("--remote-dir", default=remote.REMOTE_DIR, help=f"repo dir on --host (default {remote.REMOTE_DIR})")


def add_uninstall_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")
    p.add_argument("--dry-run", action="store_true", help="print planned changes, change nothing")
    p.add_argument("--purge", action="store_true", help="also delete config, cache and the stored key")
    p.add_argument("--port", type=int, help="port whose tailscale serve entry to remove (default: config)")


class Asker:
    """flag -> prompt (TTY) -> default -> error naming the flag."""

    def __init__(self, runner: Runner, yes: bool) -> None:
        self.runner = runner
        self.interactive = runner.interactive and not yes

    def __call__(self, value: Any, flag: str, default: Any, prompt: Callable[[], Any] | None = None) -> Any:
        if value is not None:
            return value
        if self.interactive and prompt is not None:
            try:
                return prompt()
            except tui.Cancelled:
                raise SetupError("cancelled") from None
        if default is not None:
            return default
        raise SetupError(f"no answer for {flag}: pass {flag} (no TTY or --yes)")


def engines() -> list[str]:
    return list(tts.ENGINES)


def test_tts(engine: str, voice: str, settings: dict, runner: Runner) -> None:
    """One short synthesis with the new settings (paid engines spend a fraction of a cent)."""
    r = tts.test({"engine": engine, "voice": voice, **settings})
    if not r["ok"]:
        raise SetupError(f"test call failed: {r['error']}")
    runner.say("test call: ok")


def store_key(name: str, ref: str | None, value: str | None, runner: Runner) -> None:
    if runner.dry_run:
        runner.say(f"would store key {name!r} ({'reference ' + ref if ref else 'masked value'})")
        return
    from replyline import secrets

    if ref:
        secrets.set_ref(name, ref)
        runner.say(f"key {name!r}: reference {ref}")
    else:
        runner.say(f"key {name!r}: stored in {secrets.set_value(name, value or '')}")


def plan_kokoro(args: argparse.Namespace, ask: Asker, kokoro_cfg: dict) -> tuple[dict, list[Path]]:
    """Config changes for Kokoro model paths (tts.kokoro), and the files to download (if any)."""
    changes: dict[str, Any] = {}
    for flag, key in (("kokoro_model", "model"), ("kokoro_voices", "voices")):
        v = getattr(args, flag)
        if v:
            p = Path(v).expanduser().resolve()
            if not p.is_file():
                raise SetupError(f"--{flag.replace('_', '-')}: {p} not found")
            changes[f"tts.kokoro.{key}"] = str(p)
            kokoro_cfg[key] = str(p)
    missing = [f for f in doctor.kokoro_files(kokoro_cfg) if not f.is_file()]
    if not missing:
        return changes, []
    names = ", ".join(f.name for f in missing)
    ok = ask(
        args.download_models,
        "--download-models (or --kokoro-model and --kokoro-voices)",
        None,
        lambda: tui.confirm(f"Download {names} (~340 MB) to {paths.data_dir()}?"),
    )
    if not ok:
        raise SetupError(f"Kokoro needs {names}: pass --kokoro-model/--kokoro-voices or --download-models")
    return changes, missing


def run_setup(args: argparse.Namespace, argv: list[str], runner: Runner) -> int:
    if args.host:
        return setup_remote(args, argv, runner)
    if args.machines:
        if not runner.interactive and not runner.dry_run:
            raise SetupError("--machines needs a terminal; without one use --host HOST")
        try:
            machines.run(machines.Answers.from_config(config.load()), args.remote_dir, runner, record_machine)
        except tui.Cancelled:
            raise SetupError("cancelled") from None
        return 0
    ask = Asker(runner, args.yes)
    cfg = config.load()
    say = runner.say

    # 1. dependencies
    dep = {c["name"]: c for c in doctor.deps(runner)}
    for c in dep.values():
        say(f"{'ok ' if c['ok'] else 'missing'} {c['name'][4:]}: {c['detail']}")
    if not (dep["dep:ffmpeg"]["ok"] and dep["dep:ffprobe"]["ok"]) and not args.skip_deps:
        raise SetupError("ffmpeg and ffprobe are required (brew install ffmpeg / apt install ffmpeg), or --skip-deps")
    if not paths.t3_db().exists():
        say(f"warning: T3 Code database not found at {paths.t3_db()}")

    # 2. TTS engine, voice, model files, key
    names = engines()
    cur = cfg["tts"]
    cur_engine, cur_voice = tts.split(tts.default_voice(cur))
    engine = ask(
        args.engine,
        "--engine",
        cur_engine or "kokoro",
        lambda: tui.select(
            "TTS engine", engine_rows(names, cur), default=cur_engine if cur_engine in names else names[0]
        ),
    )
    if engine not in names:
        raise SetupError(f"--engine: unknown engine {engine!r} (have: {', '.join(names)})")
    same = engine == cur_engine
    voice = ask(
        args.voice,
        "--voice",
        cur_voice if same else None,
        lambda: pick_voice(engine, cur, cur_voice if same else ""),
    )
    settings = dict(tts.settings(cur, engine))  # tts.<engine>
    speed = ask(
        args.speed,
        "--speed",
        settings.get("speed") or 1.0,
        lambda: float(tui.text("Speed", default=str(settings.get("speed") or 1.0)) or 1.0),
    )
    settings["speed"] = float(speed)
    voice_id = f"{engine}:{voice}"
    favorites = list(cur.get("favorites") or [])
    changes: dict[str, Any] = {
        "tts.default": voice_id,
        "tts.favorites": favorites if voice_id in favorites else [*favorites, voice_id],
        f"tts.{engine}.speed": float(speed),
    }
    downloads: list[Path] = []
    if engine == "kokoro":
        more, downloads = plan_kokoro(args, ask, settings)
        changes.update(more)

    key_ref, key_value = None, None
    if args.key_name:
        settings["key"] = args.key_name
        changes[f"tts.{engine}.key"] = args.key_name
    kname = doctor.key_name({engine: settings}, engine)
    if kname:
        key_ref = args.key_ref or (f"env:{args.key_env}" if args.key_env else None)
        if not key_ref and key_is_set(kname):
            say(f"key {kname!r}: already set (change it with: replyline config set-key {kname})")
        elif not key_ref:
            key_value = ask(
                None,
                "--key-ref or --key-env",
                None,
                lambda: tui.text(f"API key for {engine}", secret=True, hint="Stored in the OS keychain."),
            )
            if not key_value:
                raise SetupError("no API key entered")

    # 3. port and Tailscale
    port = int(args.port or cfg["server"]["port"])
    changes["server.port"] = port
    use_ts = ask(
        args.tailscale,
        "--tailscale",
        True,
        lambda: tui.confirm(f"Serve port {port} over Tailscale https?"),
    )
    url = args.public_url
    if use_ts:
        if not runner.which("tailscale"):
            raise SetupError("tailscale not found: install it, or pass --no-tailscale --public-url URL")
        url = url or tailscale.public_url(tailscale.status(runner), port)
        if not url:
            raise SetupError("could not read this machine's MagicDNS name: is Tailscale up? or pass --public-url")
    if url is not None:
        changes["server.publicUrl"] = url

    # 4. service and hooks
    bin_path = (args.bin or default_bin()).expanduser()
    want_service = ask(
        args.service,
        "--service",
        True,
        lambda: tui.confirm(f"Run the server as a {service.platform()} user service?"),
    )
    hook_choice = {}
    for h, flag in (("claude", args.claude), ("codex", args.codex)):
        present = runner.exists(harness.settings_file(h).parent)
        hook_choice[h] = ask(
            flag,
            f"--{h}",
            present,
            lambda h=h, present=present: tui.confirm(
                f"Install {h} hooks in {harness.settings_file(h)}?", default=present
            ),
        )

    # apply
    if runner.dry_run:
        say("dry run: planned changes")
    configedit.update(changes, runner)
    say(f"config: {config.config_file()}")
    for f in downloads:
        r = runner.run(["curl", "-fL", "--create-dirs", "-o", str(f), KOKORO_URL + f.name])
        if not r.ok:
            raise SetupError(f"download failed for {f.name}: {r.err.strip()}")
    if kname:
        if key_ref or key_value:
            store_key(kname, key_ref, key_value, runner)
        if args.key_test and not runner.dry_run:
            test_tts(engine, voice, settings, runner)
    if use_ts:
        if not runner.dry_run and tailscale.serving(runner, port):
            say(f"tailscale: {url} -> {tailscale.target(port)} (already serving)")
        else:
            r = runner.run(tailscale.serve_cmd(port))
            if not r.ok:
                msg = r.err.strip() or r.out.strip()
                if tailscale.denied(msg):
                    raise SetupError(f"{tailscale.NEEDS_ROOT}: run once `sudo {shlex.join(tailscale.serve_cmd(port))}`")
                raise SetupError(f"tailscale serve failed: {msg}")
            say(f"tailscale: {url} -> {tailscale.target(port)}")
    if want_service:
        if runner.http_status(f"http://127.0.0.1:{port}/") is not None and not service.running(runner):
            say(f"warning: something already answers on port {port}; stop it first or the service cannot bind")
        dirs = [str(Path(w).parent) for w in (runner.which("ffmpeg"), runner.which("tailscale")) if w]
        try:
            service.install(bin_path, port, service.env_path(dirs), runner)
        except RuntimeError as e:
            raise SetupError(str(e)) from e
        say(f"service: {service.service_file()} (log {service.log_file()})")
    for h, on in hook_choice.items():
        if on:
            changed = harness.install(h, bin_path, runner)
            say(f"hooks {h}: {'installed' if changed else 'already installed'} in {harness.settings_file(h)}")
            if runner.dry_run and changed:
                for e, ev in harness.EVENTS.items():
                    say(f"  {e}: {harness.command(bin_path, h, ev)}")
            if h == "codex" and changed:
                say("  codex: if Codex asks, trust the new hooks (/hooks); [features] hooks = true must be set")

    say("done. Check with: replyline doctor")
    if ask.interactive and not runner.dry_run:
        answers = machines.Answers(engine, voice, float(speed), port, bool(use_ts), bool(want_service), kname)
        try:
            machines.run(answers, args.remote_dir, runner, record_machine)
        except tui.Cancelled:
            pass
    return 0


def key_is_set(name: str) -> bool:
    from replyline import secrets

    try:
        return bool(secrets.describe(name)["set"])
    except Exception:  # noqa: BLE001 - a broken keychain means "ask again"
        return False


def engine_rows(names: list[str], tts_cfg: dict) -> list[tui.Row]:
    rows = []
    for n in names:
        try:
            cls = tts.engine_class(n)
            s = tts.settings(tts_cfg, n)
            price = cls.price(s)
            cost = f"${price:g} per 1,000 chars" if price else "free"
            if cls.secret:
                cost += " · needs a key"
            label, ok = cls.label, cls.available(s)
        except Exception:  # noqa: BLE001 - an engine that fails to import still shows
            label, ok, cost = n, False, ""
        rows.append(tui.Row(n, n, f"{label} · {cost}" + ("" if ok else " · not installed")))
    return rows


def pick_voice(engine: str, tts_cfg: dict, default: str) -> str:
    try:
        voices = tts.engine_class(engine).voices(tts.settings(tts_cfg, engine))
    except Exception:  # noqa: BLE001 - e.g. Kokoro files not downloaded yet
        voices = []
    if engine == "kokoro" and not voices:
        default = default or "bm_fable"
    if not voices:
        return tui.text("Voice", default=default)
    rows = [tui.Row(v["id"], v["id"], " · ".join(x for x in (v.get("label"), v.get("note")) if x)) for v in voices]
    return tui.select("Voice", rows, default=default or rows[0].value)


def record_machine(host: str, remote_dir: str, runner: Runner) -> None:
    data = configedit.read_user(runner)
    machines_ = [m for m in data.get("machines") or [] if m.get("host") != host]
    machines_.append({"host": host, "dir": remote_dir})
    configedit.update({"machines": machines_}, runner)


def setup_remote(args: argparse.Namespace, argv: list[str], runner: Runner) -> int:
    fwd = remote.forward_args(argv)
    tty = runner.interactive and not args.yes
    failed = []
    for host in args.host:
        runner.say(f"== {host}")
        for cmd in remote.install_cmds(host, REPO, args.remote_dir, fwd, tty):
            r = runner.run(cmd, tty="-t" in cmd)
            if not r.ok:
                runner.say(f"{host}: failed: {' '.join(cmd[:3])}: {r.err.strip()}")
                failed.append(host)
                break
        else:
            record_machine(host, args.remote_dir, runner)
    if failed:
        raise SetupError(f"remote install failed on: {', '.join(failed)}")
    return 0


def run_uninstall(args: argparse.Namespace, runner: Runner) -> int:
    cfg = config.load()
    port = int(args.port or cfg["server"]["port"])
    if not args.yes:
        if not runner.interactive:
            raise SetupError("uninstall needs confirmation: pass --yes (no TTY)")
        what = "service, tailscale serve entry, hooks" + (", config, cache and key" if args.purge else "")
        try:
            ok = tui.confirm(f"Remove Replyline's {what}?", default=False)
        except tui.Cancelled:
            ok = False
        if not ok:
            raise SetupError("cancelled")
    say = runner.say
    say(f"service: {'removed' if service.uninstall(runner) else 'not installed'}")
    if tailscale.serving(runner, port):
        runner.run(tailscale.serve_off_cmd(port))
        say(f"tailscale: stopped serving https:{port}")
    for h in ("claude", "codex"):
        say(f"hooks {h}: {'removed (backup kept)' if harness.uninstall(h, runner) else 'none found'}")
    if args.purge:
        if not runner.dry_run:
            from replyline import secrets

            for kname in doctor.key_names(cfg["tts"]):
                secrets.delete(kname)
        for d in (paths.config_dir(), paths.cache_dir()):
            if runner.exists(d):
                runner.remove(d)
                say(f"removed {d}")
    else:
        say(f"kept config in {paths.config_dir()} (use --purge to delete)")
    return 0
