"""Replyline HTTP server (stdlib). Bound to 127.0.0.1; Tailscale serve publishes it over HTTPS.

GET  /<code>                 widget page (iframed into the reply by html_render)
GET  /hls.m3u8?c=<code>&v=<voice>  HLS playlist; grows sentence by sentence (iOS).
                             Audio endpoints take v=<engine>:<voice>; unknown voices fall back to the default.
GET  /seg/<i>.ts?c=<code>&v=<voice>  one HLS segment (MPEG-TS, AAC)
GET  /say?c=<code>           whole reply as one m4a (browsers without HLS, e.g. T3 desktop)
GET  /text?c=<code>          the cleaned text that is spoken
GET  /timing.json?c=<code>   sentences with start/duration (transcript highlight)
GET  /stats.json?c=<code>    context, cache, duration, model, files
GET  /latest.json?c=<code>   newest user message id in the thread (pause on new message)
GET  /handoff.json?c=<code>  hand-off preview
GET  /voices.json?c=<code>   voices of the installed engines, favorites, default, key status, prices
GET  /sample?c=<code>&v=<voice>  a short sample in that voice (m4a, cached on disk)
POST /voice-settings?c=<code>&v=<voice>&star=1|0&default=1  star/unstar, set default (header X-Replyline: 1)
POST /context-settings?c=<code>&yellow=<t>&red=<t> | &reset=1  context ring thresholds (header X-Replyline: 1)
POST /handoff?c=<code>       /clear + hand off (header X-Replyline: 1)
POST /prepare?thread=&turn=  start synthesis, return the turn's code (local token only; hooks)

Security rules: replyline/security.py.
"""

from __future__ import annotations

import argparse
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from replyline import audio, config, paths, security, t3db, tts
from replyline.speech import timing
from replyline.widgets import context
from replyline.widgets.handoff import handoff, start_handoff
from replyline.widgets.stats import turn_stats

WIDGET = Path(__file__).with_name("widget.html")  # read per request, so edits apply live
CODES: security.Codes | None = None


def codes() -> security.Codes:
    global CODES
    if CODES is None:
        CODES = security.Codes()
    return CODES


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args: object) -> None:  # keep service logs quiet
        pass

    def resolve(self) -> tuple[str | None, str | None, str | None]:
        """(thread, turn, code). A code reaches only its own turn; raw ids need the local token."""
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        code = qs.get("c", [None])[0] or u.path.strip("/")
        hit = codes().get(code)
        if hit:
            return (*hit, code)
        if security.token_ok(self.headers.get(security.TOKEN_HEADER)):
            thread = qs.get("thread", [None])[0] or t3db.newest_mobile_thread()
            turn = qs.get("turn", [None])[0]
            if thread and not turn:
                turn = t3db.reply(thread, None)[0]
            return thread, turn, None
        return None, None, None

    def cors_ok(self) -> bool:
        _, _, code = self.resolve()
        return bool(code)

    def do_OPTIONS(self) -> None:
        if not self.cors_ok():
            return self.send(403, b"forbidden", "text/plain")
        self.send(
            204,
            b"",
            "text/plain",
            {
                "Access-Control-Allow-Methods": "GET, POST",
                "Access-Control-Allow-Headers": security.ACTION_HEADER,
                "Access-Control-Max-Age": "600",
            },
        )

    def do_POST(self) -> None:
        thread, turn, code = self.resolve()
        path = urlparse(self.path).path
        if not thread or not turn:
            return self.send(403, b"forbidden", "text/plain")
        if path == "/handoff":
            if self.headers.get(security.ACTION_HEADER) != "1" or not code:
                return self.send(403, b"forbidden", "text/plain")
            return self.send(200, json.dumps(start_handoff(thread, turn)).encode(), "application/json")
        if path == "/voice-settings":
            if self.headers.get(security.ACTION_HEADER) != "1" or not code:
                return self.send(403, b"forbidden", "text/plain")
            qs = parse_qs(urlparse(self.path).query)
            star = qs.get("star", [None])[0]
            try:
                patch = tts.favorites_patch(
                    config.load()["tts"],
                    qs.get("v", [""])[0],
                    star=None if star is None else star == "1",
                    make_default=qs.get("default", [""])[0] == "1",
                )
            except ValueError as e:
                return self.send(400, str(e).encode(), "text/plain")
            config.update({"tts": patch})
            return self.send(200, json.dumps(patch).encode(), "application/json")
        if path == "/context-settings":
            if self.headers.get(security.ACTION_HEADER) != "1" or not code:
                return self.send(403, b"forbidden", "text/plain")
            qs = parse_qs(urlparse(self.path).query, keep_blank_values=True)
            params = {k: v[0] for k, v in qs.items() if k != "c"}
            try:
                if any(len(v) > 1 for v in qs.values()):
                    raise ValueError("each setting once")
                if params == {"reset": "1"}:
                    cfg = config.unset("context", context.KEYS)
                else:
                    window = turn_stats(thread, turn).get("max")
                    cfg = config.update({"context": context.patch(params, config.load()["context"], window)})
            except ValueError as e:
                return self.send(400, str(e).encode(), "text/plain")
            return self.send(200, json.dumps({"context": cfg["context"]}).encode(), "application/json")
        if path == "/prepare" and code is None:  # local token only
            audio.job(thread, turn)
            return self.send(200, codes().code_for(thread, turn).encode(), "text/plain")
        self.send(404, b"not found", "text/plain")

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        try:
            thread, turn, code = self.resolve()
            if not thread or not turn:
                return self.send(403, b"forbidden", "text/plain")
            q = "c=" + (code or codes().code_for(thread, turn))
            if path == "/" or codes().get(path.strip("/")):
                page = WIDGET.read_text().replace("__QS__", q).replace("__CFG__", json.dumps(config.page_config()))
                return self.send(200, page.encode(), "text/html; charset=utf-8")
            if path == "/text":
                return self.send(200, audio.reply_state(thread, turn)[1].encode(), "text/plain; charset=utf-8")
            if path == "/latest.json":
                return self.send(
                    200, json.dumps({"turn": t3db.latest_user_message(thread)}).encode(), "application/json"
                )
            if path == "/handoff.json":
                return self.send(200, json.dumps(handoff(thread, turn)).encode(), "application/json")
            if path == "/stats.json":
                return self.send(200, json.dumps(turn_stats(thread, turn)).encode(), "application/json")
            tts_cfg = config.load()["tts"]
            if path == "/voices.json":
                return self.send(200, json.dumps(tts.catalog(tts_cfg)).encode(), "application/json")
            v = parse_qs(urlparse(self.path).query).get("v", [None])[0]
            if path == "/sample":
                if not v or not tts.valid(tts_cfg, v):
                    return self.send(404, b"unknown voice", "text/plain")
                return self.send_bytes(audio.sample(v).read_bytes(), "audio/mp4")
            voice = tts.resolve(tts_cfg, v)
            q += "&v=" + quote(voice, safe=":")
            j = audio.job(thread, turn, voice)
            if path == "/timing.json":
                _, text, _ = audio.reply_state(thread, turn)
                body = json.dumps({"complete": j.complete, "chunks": timing(text, j.timeline)})
                return self.send(200, body.encode(), "application/json")
            if path == "/hls.m3u8":
                return self.send(200, j.playlist(q).encode(), "application/vnd.apple.mpegurl")
            if path.startswith("/seg/"):
                seg = j.dir / f"{int(path[5:].removesuffix('.ts'))}.ts"
                if not seg.exists():
                    return self.send(404, b"no segment", "text/plain")
                return self.send_bytes(seg.read_bytes(), "video/mp2t")
            if path == "/say":
                return self.send_bytes(j.whole().read_bytes(), "audio/mp4")
            self.send(404, b"not found", "text/plain")
        except Exception as e:  # noqa: BLE001
            self.send(500, str(e).encode(), "text/plain")

    def send_bytes(self, body: bytes, mime: str) -> None:
        rng = self.headers.get("Range", "")
        if rng.startswith("bytes=") and body:
            lo_s, _, hi_s = rng[6:].partition("-")
            try:
                if lo_s:  # bytes=lo- or bytes=lo-hi
                    lo, hi = int(lo_s), min(int(hi_s) if hi_s else len(body) - 1, len(body) - 1)
                else:  # bytes=-N: the last N bytes (RFC 9110 suffix range)
                    lo, hi = max(len(body) - int(hi_s), 0), len(body) - 1
            except ValueError:
                return self.send(200, body, mime)  # unparsable Range: ignore it
            if lo > hi or lo < 0:
                return self.send(416, b"", mime, {"Content-Range": f"bytes */{len(body)}"})
            return self.send(206, body[lo : hi + 1], mime, {"Content-Range": f"bytes {lo}-{hi}/{len(body)}"})
        self.send(200, body, mime)

    def send(self, status: int, body: bytes, mime: str, extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("X-Content-Type-Options", "nosniff")
        if self.cors_ok():
            self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)


def serve(port: int | None = None, host: str = "127.0.0.1") -> None:
    cfg = config.load()
    port = port or int(cfg["server"]["port"])
    paths.cache_dir().mkdir(parents=True, exist_ok=True)
    codes()
    security.local_token()

    def warm() -> None:
        try:
            tts.engine(cfg["tts"]).warm()
        except Exception as e:  # noqa: BLE001 — server still serves stats without audio
            print(f"tts warm-up failed: {e}", flush=True)

    threading.Thread(target=warm, daemon=True).start()
    threading.Thread(target=audio.purge_loop, args=({security.CODES_NAME, audio.SAMPLES},), daemon=True).start()
    print(f"replyline on http://{host}:{port}", flush=True)
    ThreadingHTTPServer((host, port), Handler).serve_forever()


def main() -> None:
    ap = argparse.ArgumentParser(prog="replyline serve")
    ap.add_argument("--port", type=int, default=None)
    args = ap.parse_args()
    serve(args.port)


if __name__ == "__main__":
    main()
