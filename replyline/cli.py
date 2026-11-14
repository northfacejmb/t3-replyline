"""`replyline` command: serve, hook, setup, config, uninstall, doctor, hosts."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from replyline.hooks import EVENTS, HARNESSES


def build_parser() -> argparse.ArgumentParser:
    from replyline.setup import wizard

    ap = argparse.ArgumentParser(prog="replyline", description="Read-aloud and turn widgets for T3 Code.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the HTTP server")
    s.add_argument("--port", type=int, default=None)
    h = sub.add_parser("hook", help="harness hook entry point (reads the event on stdin)")
    h.add_argument("harness", choices=HARNESSES)
    h.add_argument("event", choices=EVENTS)

    wizard.add_setup_args(sub.add_parser("setup", help="install: TTS, Tailscale, service, hooks"))
    wizard.add_uninstall_args(sub.add_parser("uninstall", help="remove service, tailscale serve entry, hooks"))
    d = sub.add_parser("doctor", help="check that everything is wired")
    d.add_argument("--json", action="store_true")
    d.add_argument("--quick", action="store_true", help="skip loading the TTS engine")
    t = sub.add_parser("hosts", help="machines to install on: T3-linked environments + Tailscale peers")
    t.add_argument("--json", action="store_true")

    c = sub.add_parser("config", help="read and change settings").add_subparsers(dest="action", required=True)
    g = c.add_parser("get", help="print the merged config, or one dotted key")
    g.add_argument("key", nargs="?")
    st = c.add_parser("set", help="set a dotted key (value parsed as JSON when it parses)")
    st.add_argument("key")
    st.add_argument("value")
    st.add_argument("--no-push", action="store_true", help="do not push to machines from setup --host")
    u = c.add_parser("unset", help="remove a dotted key (back to the default)")
    u.add_argument("key")
    p = c.add_parser("push", help="copy config to other machines over SSH")
    p.add_argument("host", nargs="*", help="SSH hosts (default: machines added with setup --host)")
    p.add_argument("--include-keys", action="store_true", help="also copy the TTS API keys (or their references)")
    p.add_argument("--remote-dir", default=None, help="repo dir on the hosts (default: recorded, else ~/t3-replyline)")
    p.add_argument("--dry-run", action="store_true")
    i = c.add_parser("import", help="merge config JSON from a file or - (stdin); used by push")
    i.add_argument("file")
    k = c.add_parser("set-key", help="store an API key in the keychain (or a reference to it)")
    k.add_argument("name")
    src = k.add_mutually_exclusive_group(required=True)
    src.add_argument("--ref", help="env:NAME | op://vault/item/field | cmd:<command>")
    src.add_argument("--env", help="environment variable name (same as --ref env:NAME)")
    src.add_argument("--stdin", action="store_true", help="read the key from stdin")
    return ap


def _print_value(v: Any) -> None:
    print(v if isinstance(v, str) else json.dumps(v, indent=2))


def config_cmd(args: argparse.Namespace, runner: Any) -> int:
    from replyline.setup import configedit

    if args.action == "get":
        data = configedit.merged_view()
        try:
            _print_value(configedit.get(data, args.key) if args.key else data)
        except KeyError:
            print(f"replyline: no config key {args.key!r}", file=sys.stderr)
            return 1
        return 0
    if args.action in ("set", "unset"):
        data = configedit.read_user(runner)
        if args.action == "set":
            configedit.set_(data, args.key, configedit.parse_value(args.value))
        else:
            configedit.unset(data, args.key)
        configedit.write_user(data, runner)
        local = any(args.key == k or args.key.startswith(k + ".") for k in configedit.LOCAL_KEYS)
        if args.action == "set" and not args.no_push and not local and data.get("machines"):
            push(data, [], False, None, runner, strict=False)
        return 0
    if args.action == "import":
        text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text()
        configedit.import_(json.loads(text), runner)
        return 0
    if args.action == "set-key":
        from replyline import secrets

        if args.stdin:
            where = secrets.set_value(args.name, sys.stdin.read().strip())
            print(f"stored {args.name!r} in {where}")
        else:
            secrets.set_ref(args.name, args.ref or f"env:{args.env}")
            print(f"stored a reference for {args.name!r}")
        return 0
    if args.action == "push":
        return push(configedit.read_user(runner), args.host, args.include_keys, args.remote_dir, runner)
    raise AssertionError(args.action)


def push(
    data: dict, hosts: list[str], include_keys: bool, remote_dir: str | None, runner: Any, strict: bool = True
) -> int:
    from replyline import config
    from replyline.setup import configedit, doctor, remote

    known = {m.get("host"): m.get("dir") for m in data.get("machines") or [] if isinstance(m, dict)}
    hosts = hosts or list(known)
    if not hosts:
        print("replyline: no hosts: pass them, or add machines with `replyline setup --host`", file=sys.stderr)
        return 1
    body = json.dumps(configedit.shareable(data))
    keys: list[tuple[str, str | None, str | None]] = []
    if include_keys:
        from replyline import secrets

        for name in doctor.key_names(config.load()["tts"]):
            d = secrets.describe(name)
            if d.get("set"):
                ref = d.get("ref")
                keys.append((name, ref, None if ref else secrets.get(name)))
    failed = []
    for host in hosts:
        rdir = remote_dir or known.get(host) or remote.REMOTE_DIR
        r = runner.run(remote.push_config_cmd(host, rdir), input=body)
        for name, ref, value in keys:
            if r.ok:
                r = runner.run(remote.push_key_cmd(host, rdir, name, ref), input=value)
        runner.say(f"{host}: {'pushed' if r.ok else 'failed: ' + (r.err.strip() or 'ssh error')}")
        if not r.ok:
            failed.append(host)
    return 1 if failed and strict else 0


def main(argv: list[str] | None = None, runner: Any = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = build_parser().parse_args(argv)
    if args.cmd == "serve":
        from replyline.server import serve

        serve(args.port)
        return 0
    if args.cmd == "hook":
        from replyline.hooks import run

        run(args.harness, args.event)
        return 0

    from replyline.setup import doctor, remote, wizard
    from replyline.setup.runner import Runner

    runner = runner or Runner()
    runner.dry_run = runner.dry_run or getattr(args, "dry_run", False)
    try:
        if args.cmd == "setup":
            return wizard.run_setup(args, argv[1:], runner)
        if args.cmd == "uninstall":
            return wizard.run_uninstall(args, runner)
        if args.cmd == "config":
            return config_cmd(args, runner)
        if args.cmd == "doctor":
            report = doctor.run(runner, quick=args.quick)
            print(json.dumps(report, indent=2) if args.json else doctor.render(report))
            return 0 if report["ok"] else 1
        if args.cmd == "hosts":
            ts = remote.targets(runner)
            if args.json:
                print(json.dumps(ts, indent=2))
            for t in [] if args.json else ts:
                state = "online" if t["online"] else "offline"
                print(f"{t['ssh']:<24} {t['os'] or '?':<8} {state:<8} {', '.join(t['sources'])}")
            return 0
    except (wizard.SetupError, ValueError, OSError) as e:
        print(f"replyline: {e}", file=sys.stderr)
        return 2
    except NotImplementedError:
        print("replyline: replyline.secrets is not implemented yet", file=sys.stderr)
        return 2
    raise AssertionError(args.cmd)


if __name__ == "__main__":
    sys.exit(main())
