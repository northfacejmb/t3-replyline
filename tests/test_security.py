from __future__ import annotations

import json
import stat
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from replyline import security
from replyline.security import CODE_LEN, CODE_RE, Codes


class TestCodes:
    def test_format(self, env: SimpleNamespace) -> None:
        c = Codes().code_for("t1", "m1")
        assert len(c) == CODE_LEN == 10
        assert CODE_RE.match(c)
        assert c.isalnum()

    def test_same_turn_same_code(self, env: SimpleNamespace) -> None:
        codes = Codes()
        assert codes.code_for("t1", "m1") == codes.code_for("t1", "m1")

    def test_codes_are_unique_per_turn(self, env: SimpleNamespace) -> None:
        codes = Codes()
        made = {codes.code_for("t", f"m{i}") for i in range(500)}
        assert len(made) == 500

    def test_get_resolves_only_known_valid_codes(self, env: SimpleNamespace) -> None:
        codes = Codes()
        c = codes.code_for("t1", "m1")
        assert codes.get(c) == ("t1", "m1")
        assert codes.get("A" * 10 if c != "A" * 10 else "B" * 10) is None
        assert codes.get(None) is None
        assert codes.get("") is None
        assert codes.get(c[:-1]) is None  # wrong length
        assert codes.get(c + "x") is None

    def test_persisted_and_reloaded(self, env: SimpleNamespace) -> None:
        c = Codes().code_for("thread:1%3A2", "m1")
        again = Codes()
        assert again.get(c) == ("thread:1%3A2", "m1")
        assert again.code_for("thread:1%3A2", "m1") == c  # no new code, no duplicate line
        assert len((env.cache_dir / "codes.jsonl").read_text().splitlines()) == 1

    def test_legacy_short_codes_ignored_on_load(self, env: SimpleNamespace) -> None:
        good = "aB3dE6gH9k"
        lines = [
            json.dumps(["12", "t-old", "m-old"]),  # sequential legacy
            json.dumps(["abc123", "t-old", "m-old2"]),
            json.dumps([good, "t-new", "m-new"]),
            json.dumps(["aB3dE6gH9kX", "t-long", "m-long"]),  # too long
            "not json at all",
        ]
        (env.cache_dir / "codes.jsonl").write_text("\n".join(lines) + "\n")
        codes = Codes()
        assert codes.get("12") is None
        assert codes.get("abc123") is None
        assert codes.get(good) == ("t-new", "m-new")
        assert set(codes.by_code) == {good}
        # a legacy turn gets a fresh long code rather than its old short one
        assert CODE_RE.match(codes.code_for("t-old", "m-old"))

    def test_concurrent_requests_agree(self, env: SimpleNamespace) -> None:
        codes = Codes()
        out: list[str] = []
        ts = [threading.Thread(target=lambda: out.append(codes.code_for("t", "m"))) for _ in range(20)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        assert len(set(out)) == 1
        assert len((env.cache_dir / "codes.jsonl").read_text().splitlines()) == 1

    def test_custom_file(self, tmp_path: Path) -> None:
        f = tmp_path / "sub" / "c.jsonl"
        Codes(f).code_for("t", "m")
        assert f.exists()


class TestToken:
    def test_created_0600_and_stable(self, env: SimpleNamespace) -> None:
        tok = security.local_token()
        f = env.config_dir / "local-token"
        assert f.exists()
        assert stat.S_IMODE(f.stat().st_mode) == 0o600
        assert len(tok) >= 32
        assert security.local_token() == tok

    def test_existing_file_is_read_and_trimmed(self, env: SimpleNamespace) -> None:
        env.config_dir.mkdir(parents=True)
        (env.config_dir / "local-token").write_text("my-token\n")
        assert security.local_token() == "my-token"

    def test_token_ok(self, env: SimpleNamespace) -> None:
        tok = security.local_token()
        assert security.token_ok(tok)
        assert not security.token_ok(tok + "x")
        assert not security.token_ok(tok[:-1])
        assert not security.token_ok("")
        assert not security.token_ok(None)

    @pytest.mark.xfail(
        strict=True,
        reason="replyline/security.py:56 secrets.compare_digest raises TypeError on a non-ASCII header; should be False",
    )
    def test_token_ok_non_ascii_header_is_rejected_not_raised(self, env: SimpleNamespace) -> None:
        security.local_token()
        assert security.token_ok("tökén") is False

    def test_header_names(self) -> None:
        assert security.TOKEN_HEADER == "X-Replyline-Token"
        assert security.ACTION_HEADER == "X-Replyline"
