from __future__ import annotations

from typing import ClassVar

import pytest

from replyline.widgets.context import below, parse, patch, tokens


class TestParse:
    @pytest.mark.parametrize(
        ("raw", "want"),
        [
            ("200000", 200_000),
            (250000, 250_000),
            ("200k", 200_000),
            (" 1.5M ", 1_500_000),
            ("200,000", 200_000),
            ("60%", "60%"),
            ("62.5%", "62.5%"),
            ("100%", "100%"),
        ],
    )
    def test_valid(self, raw: object, want: object) -> None:
        assert parse(raw) == want

    @pytest.mark.parametrize(
        "raw", ["", "abc", "0", "-5", "0%", "101%", "%", "nan", "inf", "1.5", "20000001", "60 %x", None, "1e400"]
    )
    def test_invalid(self, raw: object) -> None:
        with pytest.raises(ValueError):
            parse(raw)


class TestCompare:
    def test_tokens(self) -> None:
        assert tokens(200_000, None) == 200_000
        assert tokens("60%", 200_000) == 120_000
        assert tokens("60%", None) is None

    def test_same_units_need_no_window(self) -> None:
        assert below("60%", "80%", None) and not below("80%", "60%", None)
        assert below(200_000, 250_000, None) and not below(250_000, 250_000, None)

    def test_mixed_units_use_the_window(self) -> None:
        assert below(100_000, "80%", 200_000)
        assert not below(180_000, "80%", 200_000)
        with pytest.raises(ValueError):
            below(100_000, "80%", None)


class TestPatch:
    CUR: ClassVar[dict] = {"yellow": "60%", "red": "80%"}

    def test_both(self) -> None:
        assert patch({"yellow": "200k", "red": "250000"}, self.CUR, 1_000_000) == {"yellow": 200_000, "red": 250_000}

    def test_one_checked_against_current(self) -> None:
        assert patch({"yellow": "70%"}, self.CUR, None) == {"yellow": "70%"}
        with pytest.raises(ValueError, match="below red"):
            patch({"yellow": "90%"}, self.CUR, None)

    def test_yellow_must_be_below_red(self) -> None:
        with pytest.raises(ValueError, match="below red"):
            patch({"yellow": "250k", "red": "200k"}, self.CUR, 1_000_000)
        with pytest.raises(ValueError, match="below red"):
            patch({"yellow": "80%", "red": "80%"}, self.CUR, None)

    @pytest.mark.parametrize("params", [{}, {"green": "1"}, {"yellow": "1k", "server.port": "1"}, {"reset": "1"}])
    def test_only_yellow_and_red(self, params: dict) -> None:
        with pytest.raises(ValueError, match="only yellow and red"):
            patch(params, self.CUR, 200_000)
