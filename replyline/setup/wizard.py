"""`replyline setup` and `replyline uninstall`.

Answers come from flags first, then a prompt (TTY only), then a default. With no TTY or --yes,
a question that has no safe default stops with an error naming the flag to pass.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from replyline import config, paths
from replyline.setup import configedit, doctor, harness, remote, service, tailscale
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
    p.add_argument("--engine", help="TTS engine (default: kokoro)")
    p.add_argument("--voice", help="voice name (default: config, else bm_fable)")
    p.add_argument("--speed", type=float, help="speech speed (default: config, else 1.2)")
    p.add_argument("--kokoro-model", help="existing kokoro-v1.0.onnx to use instead of downloading")
    p.add_argument("--kokoro-voices", help="existing voices-v1.0.bin to use instead of downloading")
    p.add_argument("--download-models", action=b, default=None, help="download missing Kokoro model files")
    p.add_argument("--key-ref", help="API key reference for paid engines: env:NAME | op://... | cmd:...")
    p.add_argument("--key-env", help="API key from this environment variable (same as --key-ref env:NAME)")
    p.add_argument("--key-name", help="secret name for the key (default: the engine name)")
    p.add_argument("--key-test", action=b, default=True, help="make one TTS call after storing the key")
    p.add_argument("--port", type=int, help="local server port (default: config, else 5188)")
    p.add_argument("--tailscale", action=b, default=None, help="serve the port over Tailscale https")
    p.add_argument("--public-url", help="URL the phone loads (default: detected MagicDNS https URL)")
    p.add_argument("--service", action=b, default=None, help="install the launchd/systemd service")
    p.add_argument("--claude", action=b, default=None, help="install Claude Code hooks")
    p.add_argument("--codex", action=b, default=None, help="install Codex hooks")
    p.add_argument("--bin", type=Path, help="replyline executable for service and hooks")
    p.add_argument("--host", action="append", default=[], help="install on this SSH host instead (repeatable)")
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
            got = prompt()
            if got is None:  # Ctrl-C in questionary
                raise SetupError("cancelled")
            return got
        if default is not None:
            return default
        raise SetupError(f"no answer for {flag}: pass {flag} (no TTY or --yes)")


def _q() -> Any:
    import questionary

    return questionary


def engines() -> list[str]:
    try:
        from replyline.tts import ENGINES

        return list(ENGINES)
    except ImportError:
        return ["kokoro"]


def test_tts(tts_cfg: dict, runner: Runner) -> None:
    try:
        from replyline.tts import test
    except (ImportError, AttributeError):
        runner.say("skipped the test call: replyline.tts.test is not available yet")
        return
    try:
        test(tts_cfg)
        runner.say("test call: ok")
    except Exception as e:
        raise SetupError(f"test call failed: {e}") from e


def store_key(name: str, ref: str | None, value: str | None, runner: Runner) -> None:
    if runner.dry_run:
        runner.say(f"would store key {name!r} ({'reference ' + ref if ref else 'masked value'})")
        return
    try:
        from replyline import secrets

        if ref:
            secrets.set_ref(name, ref)
            runner.say(f"key {name!r}: reference {ref}")
        else:
            runner.say(f"key {name!r}: stored in {secrets.set_value(name, value or '')}")
    except NotImplementedError as e:
        raise SetupError("replyline.secrets is not implemented yet; cannot store the key") from e


def plan_kokoro(args: argparse.Namespace, ask: Asker, tts_cfg: dict) -> tuple[dict, list[Path]]:
    """Config changes for Kokoro model paths, and the files to download (if any)."""
    changes: dict[str, Any] = {}
    for flag, key in (("kokoro_model", "model"), ("kokoro_voices", "voices")):
        v = getattr(args, flag)
        if v:
            p = Path(v).expanduser().resolve()
            if not p.is_file():
                raise SetupError(f"--{flag.replace('_', '-')}: {p} not found")
            changes[f"tts.{key}"] = str(p)
            tts_cfg[key] = str(p)
    missing = [f for f in doctor.kokoro_files(tts_cfg) if not f.is_file()]
    if not missing:
        return changes, []
    names = ", ".join(f.name for f in missing)
    ok = ask(
        args.download_models,
        "--download-models (or --kokoro-model and --kokoro-voices)",
        None,
        lambda: _q().confirm(f"Download {names} (~340 MB) to {paths.data_dir()}?", default=True).ask(),
    )
    if not ok:
        raise SetupError(f"Kokoro needs {names}: pass --kokoro-model/--kokoro-voices or --download-models")
    return changes, missing


def run_setup(args: argparse.Namespace, argv: list[str], runner: Runner) -> int:
    if args.host:
        return setup_remote(args, argv, runner)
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
    engine = ask(
        args.engine,
        "--engine",
        cur.get("engine") or "kokoro",
        lambda: _q().select("TTS engine", choices=names, default=cur.get("engine") or names[0]).ask(),
    )
    if engine not in names:
        raise SetupError(f"--engine: unknown engine {engine!r} (have: {', '.join(names)})")
    same = engine == cur.get("engine")
    voice = ask(
        args.voice,
        "--voice",
        cur.get("voice") if same else None,
        lambda: _q().text("Voice", default=str(cur.get("voice") or "") if same else "").ask(),
    )
    speed = ask(
        args.speed,
        "--speed",
        cur.get("speed") or 1.0,
        lambda: float(_q().text("Speed", default=str(cur.get("speed") or 1.0)).ask() or 1.0),
    )
    changes: dict[str, Any] = {"tts.engine": engine, "tts.voice": voice, "tts.speed": float(speed)}
    tts_cfg = {**cur, "engine": engine, "voice": voice, "speed": float(speed)}
    downloads: list[Path] = []
    if engine == "kokoro":
        more, downloads = plan_kokoro(args, ask, tts_cfg)
        changes.update(more)

    key_ref, key_value = None, None
    kname = args.key_name or doctor.key_name(tts_cfg)
    if args.key_name:
        changes["tts.keyName"] = args.key_name
    if kname:
        key_ref = args.key_ref or (f"env:{args.key_env}" if args.key_env else None)
        if not key_ref:
            key_value = ask(
                None,
                "--key-ref or --key-env",
                None,
                lambda: _q().password(f"API key for {engine} (stored in the OS keychain)").ask(),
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
        lambda: _q().confirm(f"Serve port {port} over Tailscale https (for the phone)?", default=True).ask(),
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
        lambda: _q().confirm(f"Run the server as a {service.platform()} user service?").ask(),
    )
    hook_choice = {}
    for h, flag in (("claude", args.claude), ("codex", args.codex)):
        present = runner.exists(harness.settings_file(h).parent)
        hook_choice[h] = ask(
            flag,
            f"--{h}",
            present,
            lambda h=h, present=present: (
                _q().confirm(f"Install {h} hooks ({harness.settings_file(h)}, backed up first)?", default=present).ask()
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
        store_key(kname, key_ref, key_value, runner)
        if args.key_test and not runner.dry_run:
            test_tts(tts_cfg, runner)
    if use_ts:
        r = runner.run(tailscale.serve_cmd(port))
        if not r.ok:
            raise SetupError(f"tailscale serve failed: {r.err.strip() or r.out.strip()}")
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

    if ask.interactive and not runner.dry_run:
        offer_remote(args, argv, runner)
    say("done. Check with: replyline doctor")
    return 0


def offer_remote(args: argparse.Namespace, argv: list[str], runner: Runner) -> None:
    choices = [t for t in remote.targets(runner) if t["online"] and t["os"] in ("", "linux", "macOS")]
    if not choices:
        return
    picked = (
        _q()
        .checkbox(
            "Also install on these machines (over SSH)?",
            choices=[_q().Choice(f"{t['name']} ({', '.join(t['sources'])})", value=t["ssh"]) for t in choices],
        )
        .ask()
    )
    if picked:
        args.host = picked
        setup_remote(args, argv, runner)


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
            data = configedit.read_user(runner)
            machines = [m for m in data.get("machines") or [] if m.get("host") != host]
            machines.append({"host": host, "dir": args.remote_dir})
            configedit.update({"machines": machines}, runner)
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
        if not _q().confirm(f"Remove Replyline's {what}?", default=False).ask():
            raise SetupError("cancelled")
    say = runner.say
    say(f"service: {'removed' if service.uninstall(runner) else 'not installed'}")
    if tailscale.serving(runner, port):
        runner.run(tailscale.serve_off_cmd(port))
        say(f"tailscale: stopped serving https:{port}")
    for h in ("claude", "codex"):
        say(f"hooks {h}: {'removed (backup kept)' if harness.uninstall(h, runner) else 'none found'}")
    if args.purge:
        kname = doctor.key_name(cfg["tts"])
        if kname and not runner.dry_run:
            try:
                from replyline import secrets

                secrets.delete(kname)
            except (NotImplementedError, ImportError, AttributeError):
                say("could not delete the stored key: replyline.secrets is not implemented yet")
        for d in (paths.config_dir(), paths.cache_dir()):
            if runner.exists(d):
                runner.remove(d)
                say(f"removed {d}")
    else:
        say(f"kept config in {paths.config_dir()} (use --purge to delete)")
    return 0
