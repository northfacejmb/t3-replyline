"""Shared fixtures: isolated dirs, no paid keys, a synthetic T3 database, a fake TTS engine, a live test server."""

from __future__ import annotations

import http.client
import json
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar
from urllib.parse import quote, urlencode

import numpy as np
import pytest

from replyline import audio, secrets, server, tts

PAID_KEY_VARS = ("VERCEL_AI_GATEWAY_KEY", "AI_GATEWAY_API_KEY", "OPENAI_API_KEY")


# --------------------------------------------------------------------------- isolation


@pytest.fixture(autouse=True)
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    """Point every Replyline path at tmp, blank paid-API keys, reset module-level caches."""
    ns = SimpleNamespace(
        config_dir=tmp_path / "config",
        cache_dir=tmp_path / "cache",
        data_dir=tmp_path / "data",
        t3_db=tmp_path / "t3" / "statev2.sqlite",
        t3_cli=tmp_path / "bin" / "t3",
    )
    monkeypatch.setenv("REPLYLINE_CONFIG_DIR", str(ns.config_dir))
    monkeypatch.setenv("REPLYLINE_CACHE_DIR", str(ns.cache_dir))
    monkeypatch.setenv("REPLYLINE_DATA_DIR", str(ns.data_dir))
    monkeypatch.setenv("REPLYLINE_T3_DB", str(ns.t3_db))
    monkeypatch.setenv("T3CODE_CLI_PATH", str(ns.t3_cli))
    for var in PAID_KEY_VARS:
        monkeypatch.setenv(var, "")
    ns.cache_dir.mkdir(parents=True)
    monkeypatch.setattr(secrets, "_keyring", lambda: None)  # never the real OS keychain
    monkeypatch.setattr(server, "CODES", None)
    monkeypatch.setattr(tts, "_engines", {})
    audio.CHUNKS.clear()
    audio.JOBS.clear()
    yield ns
    # let background synthesis threads finish before tmp_path disappears
    deadline = time.monotonic() + 15
    for j in list(audio.JOBS.values()):
        while not j.complete and time.monotonic() < deadline:
            time.sleep(0.02)
    audio.JOBS.clear()


@pytest.fixture
def write_config(env: SimpleNamespace) -> Callable[..., Path]:
    """write_config(tts={"default": "fake:v"}, cache={"yawnMin": 5}) -> config.json path."""

    def write(**sections: object) -> Path:
        f = env.config_dir / "config.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(sections))
        return f

    return write


# --------------------------------------------------------------------------- synthetic T3 database

SCHEMA = """
create table orchestration_v2_projection_messages (
  message_id text primary key, thread_id text not null, run_id text, role text not null,
  created_at text not null, updated_at text not null, payload_json text not null);
create table orchestration_v2_projection_runs (
  run_id text primary key, thread_id text not null, ordinal integer not null, status text not null,
  requested_at text not null, completed_at text);
create table orchestration_v2_projection_provider_turns (
  node_id text not null, started_at text, payload_json text not null);
create table orchestration_v2_projection_checkpoints (
  run_id text, payload_json text not null);
create table orchestration_v2_projection_threads (
  thread_id text primary key, payload_json text not null);
"""

T0 = datetime(2026, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class Turn:
    """One prompt and the run that answered it."""

    thread: str
    message: str  # the prompt's message id: what widgets call the "turn"
    run: str

    @property
    def query(self) -> str:
        """thread=...&turn=... for raw-id requests (ids hold ':' and '%3A', so they must be urlencoded)."""
        return urlencode({"thread": self.thread, "turn": self.message})


class T3DB:
    """Builds just the T3 tables/columns replyline.t3db reads. Every write gets a later timestamp."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.n = 0
        path.parent.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(path)
        c.executescript(SCHEMA)
        c.commit()
        c.close()

    def ts(self) -> str:
        self.n += 1
        return (T0 + timedelta(seconds=self.n)).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    def _exec(self, sql: str, args: tuple = ()) -> None:
        c = sqlite3.connect(self.path)
        try:
            c.execute(sql, args)
            c.commit()
        finally:
            c.close()

    def _scalar(self, sql: str, args: tuple = ()) -> object:
        c = sqlite3.connect(self.path)
        try:
            row = c.execute(sql, args).fetchone()
        finally:
            c.close()
        return row[0] if row else None

    def add_thread(
        self,
        thread: str,
        *,
        project: str = "proj-1",
        title: str = "Fix the parser",
        provider: str | None = "claudeAgent",
        model: str = "claude-opus-4-7",
        worktree: str | None = None,
        **extra: object,
    ) -> str:
        payload: dict = {"projectId": project, "title": title, **extra}
        if provider:
            payload["modelSelection"] = {"instanceId": provider, "model": model}
        if worktree:
            payload["worktreePath"] = worktree
        self._exec("insert into orchestration_v2_projection_threads values (?, ?)", (thread, json.dumps(payload)))
        return thread

    def add_run(
        self,
        thread: str,
        *,
        run: str | None = None,
        status: str = "completed",
        ordinal: int | None = None,
        requested_at: str | None = None,
        completed_at: str | None = None,
    ) -> str:
        if ordinal is None:
            ordinal = (
                int(
                    self._scalar("select count(*) from orchestration_v2_projection_runs where thread_id=?", (thread,))
                    or 0
                )
                + 1
            )  # type: ignore[call-overload]
        run = run or f"run:{thread}:ordinal:{ordinal}"
        self._exec(
            "insert into orchestration_v2_projection_runs values (?,?,?,?,?,?)",
            (run, thread, ordinal, status, requested_at or self.ts(), completed_at or self.ts()),
        )
        return run

    def _message(self, thread: str, role: str, payload: dict, run: str | None, mid: str | None) -> str:
        mid = mid or f"msg-{self.n + 1}"
        at = self.ts()
        self._exec(
            "insert into orchestration_v2_projection_messages values (?,?,?,?,?,?,?)",
            (mid, thread, run, role, at, at, json.dumps(payload)),
        )
        return mid

    def add_prompt(
        self,
        thread: str,
        text: str = "do the thing",
        *,
        source: str | None = "mobile",
        created_by: str | None = "user",
        run: str | None = None,
        mid: str | None = None,
    ) -> str:
        """A user message. created_by="agent" is a CLI-sent message; None omits the key (older rows)."""
        payload: dict = {"text": text}
        if source:
            payload["creationSource"] = source
        if created_by:
            payload["createdBy"] = created_by
        return self._message(thread, "user", payload, run, mid)

    def add_reply(self, thread: str, text: str, *, run: str | None = None, mid: str | None = None) -> str:
        return self._message(thread, "assistant", {"text": text}, run, mid)

    def add_provider_turn(
        self,
        run: str,
        *,
        used: int | None = 50_000,
        max_tokens: int | None = 200_000,
        out: int | None = 1_200,
        cache_expires: str | None = None,
        cache_ttl_ms: int | None = None,
        model: object = "claude-opus-4-7",
    ) -> None:
        usage = {
            "usedTokens": used,
            "maxTokens": max_tokens,
            "outputTokens": out,
            "promptCacheTtlMs": cache_ttl_ms,
            "promptCacheExpiresAt": cache_expires,
        }
        payload = {"model": model, "tokenUsage": {k: v for k, v in usage.items() if v is not None}}
        self._exec(
            "insert into orchestration_v2_projection_provider_turns values (?,?,?)",
            (f"node:run:{quote(run, safe='')}:root", self.ts(), json.dumps(payload)),
        )

    def add_checkpoint(self, run: str, files: list[dict]) -> None:
        self._exec(
            "insert into orchestration_v2_projection_checkpoints values (?,?)", (run, json.dumps({"files": files}))
        )

    def add_turn(
        self,
        thread: str,
        prompt: str = "do the thing",
        reply: str | list[str] | None = "Done.",
        *,
        source: str | None = "mobile",
        status: str = "completed",
        run: str | None = None,
        mid: str | None = None,
    ) -> Turn:
        """prompt + run + assistant reply message(s) in one call."""
        run_id = self.add_run(thread, run=run, status=status)
        message = self.add_prompt(thread, prompt, source=source, run=run_id, mid=mid)
        for text in [reply] if isinstance(reply, str) else reply or []:
            self.add_reply(thread, text, run=run_id)
        return Turn(thread, message, run_id)


@pytest.fixture
def t3(env: SimpleNamespace) -> T3DB:
    return T3DB(env.t3_db)


# --------------------------------------------------------------------------- fake TTS


class FakeEngine(tts.Engine):
    """Half a second of sine per sentence. No models, no network."""

    name = "fake"
    calls: ClassVar[list[str]] = []
    RATE = 24000

    def synth(self, sentence: str) -> tuple[np.ndarray, int]:
        FakeEngine.calls.append(sentence)
        t = np.arange(self.RATE // 2) / self.RATE
        return (0.2 * np.sin(2 * np.pi * 440 * t)).astype(np.float32), self.RATE


@pytest.fixture
def fake_engine(monkeypatch: pytest.MonkeyPatch, write_config: Callable[..., Path]) -> type[FakeEngine]:
    """Register FakeEngine in tts.ENGINES and select it in config."""
    FakeEngine.calls = []
    monkeypatch.setitem(tts.ENGINES, "fake", "tests.conftest:FakeEngine")
    write_config(tts={"default": "fake:v", "favorites": ["fake:v"], "fake": {"voices": ["v"]}})
    return FakeEngine


# --------------------------------------------------------------------------- live server


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: bytes

    @property
    def text(self) -> str:
        return self.body.decode()

    def json(self) -> object:
        return json.loads(self.body)


class Client:
    def __init__(self, port: int) -> None:
        self.port = port

    def request(
        self, method: str, path: str, headers: dict[str, str] | None = None, body: bytes | None = None
    ) -> Response:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            r = conn.getresponse()
            return Response(r.status, {k.lower(): v for k, v in r.getheaders()}, r.read())
        finally:
            conn.close()

    def get(self, path: str, headers: dict[str, str] | None = None) -> Response:
        return self.request("GET", path, headers)

    def post(self, path: str, headers: dict[str, str] | None = None) -> Response:
        return self.request("POST", path, headers, b"")

    def options(self, path: str, headers: dict[str, str] | None = None) -> Response:
        return self.request("OPTIONS", path, headers)


@pytest.fixture
def server_client(fake_engine: type[FakeEngine]) -> Iterator[Client]:
    """replyline.server.Handler on an ephemeral port, reading the synthetic DB, speaking with the fake engine."""
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield Client(httpd.server_address[1])
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


@pytest.fixture
def scenario(t3: T3DB) -> Turn:
    """A finished mobile turn on a Claude thread whose id contains ':' and '%3A'."""
    thread = t3.add_thread("thread:abc%3Adef", worktree="/work/tree")
    turn = t3.add_turn(
        thread,
        "Fix the parser",
        ["Fixed the **parser** bug. Added a `regression.py` test. All tests pass now.", "Second paragraph here."],
    )
    t3.add_provider_turn(turn.run, used=120_000, max_tokens=200_000, out=900, cache_expires="2026-01-01T01:00:00.000Z")
    t3.add_checkpoint(turn.run, [{"path": "a.py", "kind": "modified", "additions": 3, "deletions": 1}])
    return turn
