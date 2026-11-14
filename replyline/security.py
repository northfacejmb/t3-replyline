"""Who may read a turn and act on it.

- A random 10-char base62 code is the capability for exactly one (thread, turn).
  The widget URL is /<code>; CORS is sent only for valid codes (T3 sandboxes the
  iframe, origin "null", so the widget's own fetches are cross-origin).
- Raw thread/turn params need header X-Replyline-Token = the local token
  (file mode 0600, shared with the hooks on this machine).
- POST /handoff also needs header X-Replyline: 1. A custom header forces a CORS
  preflight that other websites cannot pass. Never trust tailnet origins: public
  pages can reach tailnet hosts through the browser.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import string
import threading
from pathlib import Path

from replyline import paths

CODE_LEN = 10
ALPHABET = string.ascii_letters + string.digits
CODE_RE = re.compile(rf"^[A-Za-z0-9]{{{CODE_LEN}}}$")
TOKEN_HEADER = "X-Replyline-Token"
ACTION_HEADER = "X-Replyline"
CODES_NAME = "codes.jsonl"


def codes_file() -> Path:
    return paths.cache_dir() / CODES_NAME


def token_file() -> Path:
    return paths.config_dir() / "local-token"


def local_token() -> str:
    """Create (0600) on first use, then read."""
    f = token_file()
    if not f.exists():
        f.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as fh:
                fh.write(secrets.token_urlsafe(32))
        except FileExistsError:
            pass
    return f.read_text().strip()


def token_ok(header: str | None) -> bool:
    # compare bytes: compare_digest raises TypeError on non-ASCII str, and a bad header must just fail
    return bool(header) and secrets.compare_digest(header.encode(), local_token().encode())


class Codes:
    """code <-> (thread, turn), persisted append-only in codes.jsonl."""

    def __init__(self, file: Path | None = None) -> None:
        self.file = file or codes_file()
        self.by_code: dict[str, tuple[str, str]] = {}
        self.of: dict[tuple[str, str], str] = {}
        self.lock = threading.Lock()
        if self.file.exists():
            for line in self.file.read_text().splitlines():
                try:
                    c, th, tu = json.loads(line)
                except ValueError:
                    continue
                if CODE_RE.match(c):  # sequential legacy codes are dropped
                    self.by_code[c], self.of[(th, tu)] = (th, tu), c

    def get(self, code: str | None) -> tuple[str, str] | None:
        return self.by_code.get(code) if code and CODE_RE.match(code) else None

    def code_for(self, thread: str, turn: str) -> str:
        with self.lock:
            if (thread, turn) in self.of:
                return self.of[(thread, turn)]
            c = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))
            while c in self.by_code:
                c = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))
            self.by_code[c], self.of[(thread, turn)] = (thread, turn), c
            self.file.parent.mkdir(parents=True, exist_ok=True)
            with self.file.open("a") as f:
                f.write(json.dumps([c, thread, turn]) + "\n")
            return c
