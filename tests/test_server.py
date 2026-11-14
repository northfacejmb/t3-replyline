"""replyline.server.Handler end to end: real sockets, synthetic T3 DB, fake TTS engine, no network."""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
from collections.abc import Callable
from types import SimpleNamespace

import pytest

from replyline import config, security, server
from replyline.security import CODE_RE
from replyline.widgets import handoff as handoff_mod
from tests.conftest import T3DB, Client, Response, Turn

needs_ffmpeg = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg/ffprobe missing"
)
ACTION = {security.ACTION_HEADER: "1"}


@pytest.fixture
def token() -> dict[str, str]:
    return {security.TOKEN_HEADER: security.local_token()}


@pytest.fixture
def code(server_client: Client, scenario: Turn) -> str:
    """The scenario turn's code, minted without starting synthesis (the /prepare tests cover that path)."""
    return server.codes().code_for(scenario.thread, scenario.message)


def has_cors(r: Response) -> bool:
    return r.headers.get("access-control-allow-origin") == "*"


class TestAccess:
    @pytest.mark.parametrize(
        "path",
        [
            "/",
            "/text",
            "/stats.json",
            "/latest.json",
            "/handoff.json",
            "/timing.json",
            "/hls.m3u8",
            "/say",
            "/seg/0.ts",
        ],
    )
    def test_forbidden_without_code_or_token(self, server_client: Client, scenario: Turn, path: str) -> None:
        r = server_client.get(path)
        assert r.status == 403
        assert not has_cors(r)

    def test_unknown_well_formed_code_forbidden(self, server_client: Client, scenario: Turn) -> None:
        assert server_client.get("/stats.json?c=AAAAAAAAAA").status == 403
        assert server_client.get("/AAAAAAAAAA").status == 403

    def test_raw_params_without_token_forbidden(self, server_client: Client, scenario: Turn) -> None:
        r = server_client.get(f"/stats.json?{scenario.query}")
        assert r.status == 403

    def test_bad_token_forbidden(self, server_client: Client, scenario: Turn) -> None:
        security.local_token()
        bad = {security.TOKEN_HEADER: "wrong"}
        assert server_client.get(f"/stats.json?{scenario.query}", bad).status == 403
        assert server_client.post(f"/prepare?{scenario.query}", bad).status == 403

    def test_non_ascii_token_forbidden(self, server_client: Client, scenario: Turn) -> None:
        security.local_token()
        bad = {security.TOKEN_HEADER: "tökén"}  # http.client sends it latin-1 encoded
        assert server_client.get(f"/stats.json?{scenario.query}", bad).status == 403
        assert server_client.post(f"/prepare?{scenario.query}", bad).status == 403

    def test_token_reaches_raw_thread_without_cors(
        self, server_client: Client, scenario: Turn, token: dict[str, str]
    ) -> None:
        r = server_client.get(f"/stats.json?{scenario.query}", token)
        assert r.status == 200
        assert r.json()["used"] == 120_000
        assert not has_cors(r)  # CORS is for valid codes only

    def test_token_without_ids_uses_newest_mobile_thread(
        self, server_client: Client, scenario: Turn, token: dict[str, str]
    ) -> None:
        r = server_client.get("/latest.json", token)
        assert r.status == 200
        assert r.json() == {"turn": scenario.message}

    def test_valid_code_gets_cors(self, server_client: Client, code: str) -> None:
        r = server_client.get(f"/latest.json?c={code}")
        assert r.status == 200 and has_cors(r)

    def test_code_cannot_reach_another_turn(self, server_client: Client, scenario: Turn, t3: T3DB, code: str) -> None:
        other = t3.add_turn("other-thread", "secret question", "secret answer")
        r = server_client.get(f"/text?c={code}&thread=other-thread&turn={other.message}")
        assert "secret" not in r.text

    def test_security_headers(self, server_client: Client, code: str) -> None:
        r = server_client.get(f"/latest.json?c={code}")
        assert r.headers["cache-control"] == "no-store"
        assert r.headers["x-content-type-options"] == "nosniff"


class TestPrepare:
    def test_returns_ten_char_code(self, server_client: Client, scenario: Turn, token: dict[str, str]) -> None:
        r = server_client.post(f"/prepare?{scenario.query}", token)
        assert r.status == 200
        assert CODE_RE.match(r.text) and len(r.text) == 10

    def test_same_turn_same_code(self, server_client: Client, scenario: Turn, token: dict[str, str]) -> None:
        url = f"/prepare?{scenario.query}"
        assert server_client.post(url, token).text == server_client.post(url, token).text

    def test_needs_token(self, server_client: Client, scenario: Turn) -> None:
        assert server_client.post(f"/prepare?{scenario.query}").status == 403

    def test_a_code_cannot_prepare(self, server_client: Client, code: str) -> None:
        assert server_client.post(f"/prepare?c={code}").status in (403, 404)

    def test_code_is_persisted(self, server_client: Client, env: SimpleNamespace, code: str) -> None:
        assert code in (env.cache_dir / "codes.jsonl").read_text()


class TestOptions:
    def test_valid_code_preflight(self, server_client: Client, code: str) -> None:
        r = server_client.options(f"/handoff?c={code}")
        assert r.status == 204
        assert has_cors(r)
        assert r.headers["access-control-allow-methods"] == "GET, POST"
        assert r.headers["access-control-allow-headers"] == security.ACTION_HEADER

    def test_no_code_forbidden(self, server_client: Client, scenario: Turn) -> None:
        r = server_client.options("/handoff")
        assert r.status == 403 and not has_cors(r)

    def test_token_alone_is_not_enough_for_cors(
        self, server_client: Client, scenario: Turn, token: dict[str, str]
    ) -> None:
        r = server_client.options(f"/handoff?{scenario.query}", token)
        assert r.status == 403


class FakeT3:
    """Stands in for the `t3` CLI inside replyline.widgets.handoff."""

    def __init__(self, stdout: str = "") -> None:
        self.calls: list[tuple[list[str], str | None]] = []
        self.stdout = stdout
        self.done = threading.Event()

    def run(self, args: list[str], input: str | None = None, **_: object) -> SimpleNamespace:
        if "--help" in args:  # handoff's fresh-context feature check: this CLI has no such flag
            return SimpleNamespace(returncode=0, stdout="Usage: t3 thread send [--wait] [--json]", stderr="")
        self.calls.append((args, input))
        if "--wait" not in args and args[2:3] == ["send"]:
            self.done.set()
        if args[2:3] == ["start"]:
            self.done.set()
        return SimpleNamespace(returncode=0, stdout=self.stdout, stderr="")


@pytest.fixture
def fake_t3(monkeypatch: pytest.MonkeyPatch) -> FakeT3:
    fake = FakeT3(stdout=json.dumps({"threadId": "new-thread"}))
    monkeypatch.setattr(handoff_mod, "subprocess", SimpleNamespace(run=fake.run))
    monkeypatch.setattr(handoff_mod, "_flag_cache", {})
    return fake


class TestHandoffPost:
    def test_needs_action_header(self, server_client: Client, code: str, fake_t3: FakeT3) -> None:
        assert server_client.post(f"/handoff?c={code}").status == 403
        assert server_client.post(f"/handoff?c={code}", {security.ACTION_HEADER: "0"}).status == 403
        assert fake_t3.calls == []

    def test_token_without_code_forbidden_even_with_header(
        self, server_client: Client, scenario: Turn, token: dict[str, str], fake_t3: FakeT3
    ) -> None:
        r = server_client.post(f"/handoff?{scenario.query}", {**token, **ACTION})
        assert r.status == 403
        assert fake_t3.calls == []

    def test_claude_thread_clears_then_sends(
        self, server_client: Client, code: str, scenario: Turn, fake_t3: FakeT3
    ) -> None:
        r = server_client.post(f"/handoff?c={code}", ACTION)
        assert r.status == 200 and has_cors(r)
        assert r.json() == {"ok": True, "same": True}
        assert fake_t3.done.wait(5)
        (clear_args, _), (send_args, text) = fake_t3.calls
        assert "/clear" in clear_args and "--wait" in clear_args and scenario.thread in clear_args
        assert send_args[-2:] == [scenario.thread, "-"]
        assert text is not None and "I cleared this session" in text and "> Fix the parser" in text

    def test_other_provider_starts_new_thread(
        self, server_client: Client, t3: T3DB, token: dict[str, str], fake_t3: FakeT3
    ) -> None:
        t3.add_thread("cx", provider="codex", model="gpt-5-codex", project="proj-9", title="Codex job")
        turn = t3.add_turn("cx", "do codex thing", "codex did it")
        code = server_client.post(f"/prepare?thread=cx&turn={turn.message}", token).text
        r = server_client.post(f"/handoff?c={code}", ACTION)
        assert r.status == 200
        assert r.json() == {"ok": True, "threadId": "new-thread"}
        ((args, text),) = fake_t3.calls
        assert args[1:3] == ["thread", "start"]
        assert ["--provider", "codex", "--model", "gpt-5-codex"] == args[
            args.index("--provider") : args.index("--provider") + 4
        ]
        assert args[-2:] == ["proj-9", "-"]
        assert "↪ Codex job" in args
        assert text is not None and "Continue the work from T3 thread cx" in text


class TestJsonEndpoints:
    def test_stats(self, server_client: Client, code: str, scenario: Turn) -> None:
        d = server_client.get(f"/stats.json?c={code}").json()
        assert d["status"] == "completed" and d["latest"] is True
        assert (d["used"], d["max"]) == (120_000, 200_000)
        assert d["files"] == [{"p": "a.py", "k": "modified", "a": 3, "d": 1}]

    def test_latest_tracks_new_messages(self, server_client: Client, code: str, scenario: Turn, t3: T3DB) -> None:
        assert server_client.get(f"/latest.json?c={code}").json() == {"turn": scenario.message}
        newer = t3.add_prompt(scenario.thread, "another one", source="mobile")
        assert server_client.get(f"/latest.json?c={code}").json() == {"turn": newer}

    def test_handoff_preview(self, server_client: Client, code: str) -> None:
        d = server_client.get(f"/handoff.json?c={code}").json()
        assert d["same"] is True and d["project"] == "proj-1" and d["title"] == "↪ Fix the parser"
        assert "It worked in /work/tree." in d["text"]

    def test_text_is_cleaned_speech(self, server_client: Client, code: str) -> None:
        r = server_client.get(f"/text?c={code}")
        assert r.headers["content-type"].startswith("text/plain")
        assert (
            r.text == "Fixed the parser bug. Added a regression.py test. All tests pass now.\n\nSecond paragraph here."
        )

    def test_widget_page_substitutes_placeholders(self, server_client: Client, code: str) -> None:
        r = server_client.get(f"/{code}")
        assert r.status == 200 and r.headers["content-type"].startswith("text/html")
        assert "__QS__" not in r.text and "__CFG__" not in r.text
        assert f"c={code}" in r.text

    def test_unknown_path_not_found(self, server_client: Client, code: str) -> None:
        assert server_client.get(f"/nope.json?c={code}").status == 404


@needs_ffmpeg
class TestAudio:
    def test_timing(self, server_client: Client, code: str, fake_engine: type) -> None:
        d = server_client.get(f"/timing.json?c={code}").json()
        # job runs in the background: poll until it is complete
        import time

        deadline = time.monotonic() + 20
        while not d["complete"] and time.monotonic() < deadline:
            time.sleep(0.1)
            d = server_client.get(f"/timing.json?c={code}").json()
        assert d["complete"] is True
        chunks = d["chunks"]
        assert [c["text"] for c in chunks] == [
            "Fixed the parser bug.",
            "Added a regression.py test.",
            "All tests pass now.",
            "Second paragraph here.",
        ]
        assert [c["p"] for c in chunks] == [False, False, False, True]
        assert [c["t"] for c in chunks] == [0.0, 0.5, 1.0, 1.5]
        assert all(c["d"] == 0.5 for c in chunks)
        assert fake_engine.calls == [c["text"] for c in chunks]

    def test_hls_playlist_and_segment(self, server_client: Client, code: str) -> None:
        pl = server_client.get(f"/hls.m3u8?c={code}")
        assert pl.status == 200
        assert pl.headers["content-type"] == "application/vnd.apple.mpegurl"
        assert has_cors(pl)
        lines = pl.text.splitlines()
        assert lines[0] == "#EXTM3U"
        assert "#EXT-X-PLAYLIST-TYPE:VOD" in lines and lines[-1] == "#EXT-X-ENDLIST"
        segs = [x for x in lines if x.startswith("seg/")]
        assert segs and segs[0] == f"seg/0.ts?c={code}&v=fake:v"  # segments keep the voice
        dur = float(next(x for x in lines if x.startswith("#EXTINF:")).split(":")[1].rstrip(","))
        assert 1.5 < dur < 2.5

        seg = server_client.get("/" + segs[0])
        assert seg.status == 200 and seg.headers["content-type"] == "video/mp2t"
        assert seg.body[0] == 0x47  # MPEG-TS sync byte
        assert len(seg.body) % 188 == 0

    def test_missing_segment_404(self, server_client: Client, code: str) -> None:
        server_client.get(f"/hls.m3u8?c={code}")
        assert server_client.get(f"/seg/99.ts?c={code}").status == 404

    def test_say_whole_file_and_ranges(self, server_client: Client, code: str) -> None:
        full = server_client.get(f"/say?c={code}")
        assert full.status == 200 and full.headers["content-type"] == "audio/mp4"
        assert full.headers["accept-ranges"] == "bytes"
        assert full.body[4:8] == b"ftyp"
        n = len(full.body)

        head = server_client.get(f"/say?c={code}", {"Range": "bytes=0-99"})
        assert head.status == 206
        assert head.headers["content-range"] == f"bytes 0-99/{n}"
        assert head.body == full.body[:100]

        tail = server_client.get(f"/say?c={code}", {"Range": "bytes=100-"})
        assert tail.status == 206
        assert tail.headers["content-range"] == f"bytes 100-{n - 1}/{n}"
        assert tail.body == full.body[100:]

        clamped = server_client.get(f"/say?c={code}", {"Range": f"bytes={n - 10}-{n + 500}"})
        assert clamped.headers["content-range"] == f"bytes {n - 10}-{n - 1}/{n}"
        assert clamped.body == full.body[-10:]

    def test_say_suffix_range(self, server_client: Client, code: str) -> None:
        full = server_client.get(f"/say?c={code}")
        n = len(full.body)
        r = server_client.get(f"/say?c={code}", {"Range": "bytes=-10"})
        assert r.status == 206
        assert r.headers["content-range"] == f"bytes {n - 10}-{n - 1}/{n}"
        assert r.body == full.body[-10:]
        whole = server_client.get(f"/say?c={code}", {"Range": f"bytes=-{n + 500}"})
        assert whole.headers["content-range"] == f"bytes 0-{n - 1}/{n}" and whole.body == full.body

    def test_segment_is_decodable(
        self, server_client: Client, code: str, tmp_path_factory: pytest.TempPathFactory
    ) -> None:
        pl = server_client.get(f"/hls.m3u8?c={code}").text
        seg = server_client.get("/" + next(x for x in pl.splitlines() if x.startswith("seg/")))
        f = tmp_path_factory.mktemp("seg") / "0.ts"
        f.write_bytes(seg.body)
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(f)],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        assert "aac" in out


class TestWithoutFfmpegDependencies:
    def test_endpoints_that_do_not_synthesize_work_without_a_job(self, server_client: Client, code: str) -> None:
        for path in ("/stats.json", "/latest.json", "/handoff.json", "/text"):
            assert server_client.get(f"{path}?c={code}").status == 200


_ = Callable  # keep typing import used for fixtures above


class TestContextSettings:
    def post(self, c: Client, q: str, headers: dict[str, str] | None = None) -> Response:
        return c.post(f"/context-settings?{q}", ACTION if headers is None else headers)

    def test_needs_code_and_action_header(self, server_client: Client, code: str, token: dict[str, str]) -> None:
        q = f"c={code}&yellow=200k&red=250k"
        r = self.post(server_client, q, {})
        assert r.status == 403  # no X-Replyline header
        assert self.post(server_client, "yellow=200k&red=250k").status == 403  # no code
        assert self.post(server_client, "c=AAAAAAAAAA&yellow=200k&red=250k").status == 403  # unknown code
        assert (
            self.post(server_client, "yellow=200k&red=250k", {**ACTION, **token}).status == 403
        )  # token is not a code
        assert "context" not in config.user_file()

    def test_saves_and_applies(self, server_client: Client, code: str) -> None:
        r = self.post(server_client, f"c={code}&yellow=200k&red=250000")
        assert r.status == 200 and has_cors(r)
        assert r.json() == {"context": {"yellow": 200_000, "red": 250_000}}
        assert config.user_file()["context"] == {"yellow": 200_000, "red": 250_000}
        page = server_client.get(f"/{code}").text
        assert '"context": {"yellow": 200000, "red": 250000}' in page

    def test_percent_and_mixed_units_use_the_turn_window(self, server_client: Client, code: str) -> None:
        assert self.post(server_client, f"c={code}&yellow=100k&red=80%25").status == 200  # window 200k: 100k < 160k
        r = self.post(server_client, f"c={code}&yellow=170k&red=80%25")
        assert r.status == 400 and "below red" in r.text

    @pytest.mark.parametrize(
        "q",
        [
            "yellow=250k&red=200k",
            "yellow=abc&red=200k",
            "yellow=0%25&red=80%25",
            "yellow=60%25&red=120%25",
            "yellow=200k&red=250k&server.port=1",
            "yellow=200k&red=250k&cache=1",
            "yellow=200k&yellow=210k&red=250k",
            "",
        ],
    )
    def test_rejects_bad_values_and_extra_keys(self, server_client: Client, code: str, q: str) -> None:
        r = self.post(server_client, f"c={code}&{q}")
        assert r.status == 400
        assert "context" not in config.user_file()

    def test_reset_restores_defaults(self, server_client: Client, code: str, write_config: Callable) -> None:
        write_config(context={"yellow": 200_000, "red": 250_000}, audio={"stopOnNewMessage": False})
        r = self.post(server_client, f"c={code}&reset=1")
        assert r.status == 200 and r.json() == {"context": config.DEFAULTS["context"]}
        assert "context" not in config.user_file()
        assert config.user_file()["audio"] == {"stopOnNewMessage": False}

    def test_preflight_only_for_a_valid_code(self, server_client: Client, code: str) -> None:
        assert server_client.options(f"/context-settings?c={code}").status == 204
        r = server_client.options("/context-settings?c=AAAAAAAAAA")
        assert r.status == 403 and not has_cors(r)
