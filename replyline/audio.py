"""Reply -> audio: sentence-by-sentence synthesis into HLS segments, plus a whole-file fallback.

A Job follows one turn's reply as it streams in. Each finished sentence is
synthesized; once ≥2 s of audio is buffered it is written as one or more ≤6 s
MPEG-TS segments with continuous timestamps (durations measured by ffprobe).
The timeline (start t, duration d per sentence) drives the transcript highlight.
Audio unplayed for 7 days is deleted and rebuilt on the next tap.
"""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path

import numpy as np

from replyline import config, paths, t3db, tts
from replyline.speech import sentences, speech_text

MAX_AGE_DAYS = 7
SEG_MIN, SEG_MAX = 2.0, 6.0  # seconds per HLS segment
SYNTH_LOCK = threading.Lock()
CHUNKS: OrderedDict[str, tuple[np.ndarray, int]] = OrderedDict()  # (engine key, sentence) -> audio


def reply_state(thread: str, turn: str | None) -> tuple[str | None, str, bool]:
    """(turn id, spoken text, finished)."""
    tid, md, finished = t3db.reply(thread, turn)
    return tid, speech_text(md), finished


def synth_chunk(engine: tts.Engine, chunk: str) -> tuple[np.ndarray, int]:
    key = hashlib.sha1(f"{engine.key()}|{chunk}".encode()).hexdigest()
    with SYNTH_LOCK:  # one synthesis at a time; a second caller waits and then hits the cache
        if key not in CHUNKS:
            CHUNKS[key] = engine.synth(chunk)
            while len(CHUNKS) > 3000:
                CHUNKS.popitem(last=False)
        CHUNKS.move_to_end(key)
        return CHUNKS[key]


def encode(samples: np.ndarray, rate: int, out: Path, fmt: str, offset: float = 0.0) -> None:
    import soundfile as sf

    wav = io.BytesIO()
    sf.write(wav, samples, rate, format="WAV")
    args = ["ffmpeg", "-loglevel", "error", "-y", "-f", "wav", "-i", "pipe:0", "-c:a", "aac", "-b:a", "64k"]
    if fmt == "mpegts":
        args += ["-output_ts_offset", f"{offset:.3f}", "-muxdelay", "0", "-muxpreload", "0"]
    else:
        args += ["-movflags", "+faststart"]
    tmp = out.with_name(out.name + f".{threading.get_ident()}.tmp")
    subprocess.run(args + ["-f", fmt, str(tmp)], input=wav.getvalue(), check=True)
    tmp.rename(out)


def probe_duration(path: Path) -> float | None:
    real = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    return float(real) if real else None


SAMPLES = "samples"  # cache_dir()/samples: one voice sample per voice, kept by the purge


def job_dir(thread: str, turn: str, engine_key: str) -> Path:
    return paths.cache_dir() / hashlib.sha1(f"{thread}|{turn}|{engine_key}".encode()).hexdigest()[:20]


class Job:
    """Turns one reply into HLS segments, sentence by sentence, as its text arrives."""

    def __init__(self, thread: str, turn: str, engine: tts.Engine | None = None) -> None:
        self.thread, self.turn = thread, turn
        self.engine = engine or tts.engine(config.load()["tts"])
        self.dir = job_dir(thread, turn, self.engine.key())
        self.cond = threading.Condition()
        self.durations: list[float] = []
        self.timeline: list[dict] = []  # per sentence: start t, duration d (seconds)
        self.complete = False
        self.error = ""
        manifest = self.dir / "manifest.json"
        if manifest.exists():
            m = json.loads(manifest.read_text())
            self.durations, self.complete = m["durations"], m["complete"]
            self.timeline = m.get("timeline") or []
            segs_ok = all((self.dir / f"{i}.ts").exists() for i in range(len(self.durations)))
            if not self.complete or not self.timeline or not segs_ok:
                self.durations, self.complete = [], False
        if not self.complete:
            shutil.rmtree(self.dir, ignore_errors=True)
            self.dir.mkdir(parents=True, exist_ok=True)
            threading.Thread(target=self.run, daemon=True).start()
        self.dir.touch()

    def run(self) -> None:
        try:
            used, buf, rate, idle = 0, [], 24000, 0
            spans: list[tuple[int, int]] = []  # (offset, length) in samples of each sentence in buf
            while True:
                _, text, finished = reply_state(self.thread, self.turn)
                chunks = sentences(text) if text else []
                ready = chunks if finished else chunks[:-1]  # the last sentence may still grow
                for c in ready[used:]:
                    samples, rate = synth_chunk(self.engine, c)
                    spans.append((sum(len(b) for b in buf), len(samples)))
                    buf.append(samples)
                    used += 1
                    if sum(len(b) for b in buf) / rate >= SEG_MIN:
                        self.emit(np.concatenate(buf), rate, spans)
                        buf, spans = [], []
                if finished and used >= len(chunks):
                    if buf:
                        self.emit(np.concatenate(buf), rate, spans)
                    break
                idle = idle + 1 if not ready[used:] else 0
                if idle > 3600:  # an hour with nothing new: give up
                    break
                time.sleep(1)
        except Exception as e:  # noqa: BLE001
            self.error = str(e)
            print(f"job {self.turn}: {e}", file=sys.stderr, flush=True)
        with self.cond:
            self.complete = True
            self.cond.notify_all()
        (self.dir / "manifest.json").write_text(
            json.dumps({"durations": self.durations, "timeline": self.timeline, "complete": True})
        )

    def emit(self, samples: np.ndarray, rate: int, spans: list[tuple[int, int]]) -> None:
        """Write samples as one or more ≤6 s segments with continuous timestamps."""
        t0 = sum(self.durations)
        with self.cond:
            self.timeline += [{"t": round(t0 + o / rate, 3), "d": round(n / rate, 3)} for o, n in spans]
        step = int(SEG_MAX * rate)
        for i in range(0, len(samples), step):
            piece = samples[i : i + step]
            out = self.dir / f"{len(self.durations)}.ts"
            encode(piece, rate, out, "mpegts", offset=sum(self.durations))
            real = probe_duration(out)
            with self.cond:
                self.durations.append(real if real else len(piece) / rate)
                self.cond.notify_all()

    def playlist(self, qs: str) -> str:
        with self.cond:  # wait briefly for the first segment so playback starts at once
            self.cond.wait_for(lambda: self.durations or self.complete, timeout=20)
            durs, complete = list(self.durations), self.complete
        return playlist(durs, complete, qs)

    def whole(self) -> Path:
        """Single m4a (for browsers without HLS), built from the cached sentences."""
        out = self.dir / "all.m4a"
        if not out.exists():
            _, text, _ = reply_state(self.thread, self.turn)
            parts = [synth_chunk(self.engine, c) for c in sentences(text)]
            encode(np.concatenate([p[0] for p in parts]), parts[0][1], out, "mp4")
        return out


def playlist(durations: list[float], complete: bool, qs: str) -> str:
    lines = [
        "#EXTM3U",
        "#EXT-X-VERSION:3",
        f"#EXT-X-TARGETDURATION:{int(SEG_MAX) + 1}",
        "#EXT-X-MEDIA-SEQUENCE:0",
        "#EXT-X-PLAYLIST-TYPE:" + ("VOD" if complete else "EVENT"),
        "#EXT-X-START:TIME-OFFSET=0,PRECISE=YES",
    ]
    for i, d in enumerate(durations):
        lines += [f"#EXTINF:{d:.3f},", f"seg/{i}.ts?{qs}"]
    if complete:
        lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines) + "\n"


JOBS: dict[str, Job] = {}
JOBS_LOCK = threading.Lock()


def job(thread: str, turn: str, voice: str | None = None) -> Job:
    """The job for this turn in this voice id (default voice when None)."""
    engine = tts.engine(config.load()["tts"], voice)
    key = f"{thread}|{turn}|{engine.key()}"
    with JOBS_LOCK:
        j = JOBS.get(key)
        if j is None or (j.complete and not (j.dir / "manifest.json").exists()):
            j = JOBS[key] = Job(thread, turn, engine)
        j.dir.touch()
        return j


def sample(voice: str) -> Path:
    """A short fixed sentence in this voice as m4a, cached on disk so each voice is synthesized once."""
    engine = tts.engine(config.load()["tts"], voice)
    name = hashlib.sha1(f"{engine.key()}|{tts.SAMPLE_TEXT}".encode()).hexdigest()[:20]
    out = paths.cache_dir() / SAMPLES / f"{name}.m4a"
    if not out.exists():
        samples, rate = synth_chunk(engine, tts.SAMPLE_TEXT)
        out.parent.mkdir(parents=True, exist_ok=True)
        encode(samples, rate, out, "mp4")
    return out


def purge_loop(keep: set[str]) -> None:
    """Delete job dirs unplayed for MAX_AGE_DAYS. `keep`: file names never deleted (codes)."""
    while True:
        cutoff = time.time() - MAX_AGE_DAYS * 86400
        for d in paths.cache_dir().iterdir():
            if d.name not in keep and d.stat().st_mtime < cutoff:
                shutil.rmtree(d, ignore_errors=True) if d.is_dir() else d.unlink(missing_ok=True)
        time.sleep(6 * 3600)
