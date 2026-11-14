"""Fixtures for the hook tests: a tiny T3 DB, a fake Replyline server, and an isolated environment."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Self

import pytest

THREAD = "mcp:thread-1"
PUBLIC = "https://box.tailnet.ts.net:5188"


def make_db(path: Path) -> None:
    c = sqlite3.connect(path)
    c.execute(
        "create table orchestration_v2_projection_messages (message_id text, thread_id text, role text,"
        " payload_json text, updated_at text, created_at text, run_id text)"
    )
    c.execute(
        "create table orchestration_v2_projection_provider_threads (provider_thread_id text, thread_id text,"
        " updated_at text)"
    )
    c.commit()
    c.close()


def add_message(
    path: Path, mid: str, text: str, source: str = "mobile", by: str = "user", thread: str = THREAD
) -> None:
    payload = json.dumps({"text": text, "creationSource": source, "createdBy": by})
    c = sqlite3.connect(path, timeout=5)
    n = c.execute("select count(*) from orchestration_v2_projection_messages").fetchone()[0]
    c.execute(
        "insert into orchestration_v2_projection_messages values (?,?,?,?,?,?,?)",
        (mid, thread, "user", payload, f"2026-11-14T10:00:{n:02d}Z", f"2026-11-14T10:00:{n:02d}Z", None),
    )
    c.commit()
    c.close()


def add_native(path: Path, native: str, thread: str) -> None:
    c = sqlite3.connect(path)
    c.execute(
        "insert into orchestration_v2_projection_provider_threads values (?,?,?)",
        (f"provider-thread:provider:codex:native-thread:{native}", thread, "2026-11-14T10:00:00Z"),
    )
    c.commit()
    c.close()


class FakeServer:
    """Stands in for `replyline serve`: records POSTs and answers /prepare with a fixed code."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, dict[str, str]]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                outer.requests.append((self.path, dict(self.headers)))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"abc123XYZ0\n")

            def log_message(self, *args: object) -> None:
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.port: int = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> Self:
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def free_port() -> int:
    with FakeServer() as s:
        return s.port  # closed again on exit: nothing listens there


@pytest.fixture
def hook_db(env: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Hook-shaped T3 DB on top of conftest's isolation; returns the DB path. T3CODE_THREAD_ID is set to THREAD."""
    db = tmp_path / "statev2.sqlite"
    make_db(db)
    monkeypatch.setenv("REPLYLINE_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("REPLYLINE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("REPLYLINE_T3_DB", str(db))
    monkeypatch.setenv("T3CODE_THREAD_ID", THREAD)
    return db


def write_config(tmp_path: Path, port: int, **extra: object) -> None:
    cfg: dict = {"server": {"port": port, "publicUrl": PUBLIC}, **extra}
    (tmp_path / "config").mkdir(exist_ok=True)
    (tmp_path / "config" / "config.json").write_text(json.dumps(cfg))


@pytest.fixture
def server() -> Iterator[FakeServer]:
    with FakeServer() as s:
        yield s
