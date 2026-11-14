"""`replyline` command. Skeleton: `serve` and `hook`. setup/config/uninstall/doctor come next."""

from __future__ import annotations

import argparse
import sys

from replyline.hooks import EVENTS, HARNESSES


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="replyline", description="Read-aloud and turn widgets for T3 Code.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the HTTP server")
    s.add_argument("--port", type=int, default=None)
    h = sub.add_parser("hook", help="harness hook entry point (reads the event on stdin)")
    h.add_argument("harness", choices=HARNESSES)
    h.add_argument("event", choices=EVENTS)
    args = ap.parse_args(argv)
    if args.cmd == "serve":
        from replyline.server import serve

        serve(args.port)
    elif args.cmd == "hook":
        from replyline.hooks import run

        run(args.harness, args.event)
    return 0


if __name__ == "__main__":
    sys.exit(main())
