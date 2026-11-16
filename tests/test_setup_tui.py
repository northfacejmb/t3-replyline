"""The cdb-style picker: key parsing and list/text state, rendered without a terminal."""

from __future__ import annotations

import re

from replyline.setup.tui import ListState, Row, TextState, parse_keys

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def plain(lines: list[str]) -> list[str]:
    return [ANSI.sub("", ln) for ln in lines]


def rows(*names: str) -> list[Row]:
    return [Row(n, n, f"detail {n}") for n in names]


def feed(st: ListState | TextState, *keys: str | tuple[str, int]) -> str | None:
    out = None
    for k in keys:
        out = st.handle(k)
    return out


def test_parse_keys() -> None:
    assert parse_keys("\x1b[A\x1b[Bab\r") == ["up", "down", "a", "b", "enter"]
    assert parse_keys("\x1b") == ["esc"]
    assert parse_keys("\x7f\t \x03\x01") == ["backspace", "tab", "space", "ctrl-c", "ctrl-a"]
    assert parse_keys("\x1b[<0;10;4M\x1b[<0;10;4m") == [("click", 4)]
    assert parse_keys("\x1b[<64;1;1M\x1b[<65;1;1M") == ["wheel-up", "wheel-down"]
    assert parse_keys("\x1bOA") == ["up"]


def test_select_arrows_and_enter() -> None:
    st = ListState("Pick", rows("alpha", "beta", "gamma"))
    assert feed(st, "down", "down", "down") is None
    assert st.result() == "gamma"  # clamped at the end
    assert feed(st, "up", "enter") == "done"
    assert st.result() == "beta"


def test_filter_and_esc() -> None:
    st = ListState("Pick", rows("alpha", "beta", "gamma"))
    feed(st, "m", "m")
    assert [st.rows[i].label for i in st.visible()] == ["gamma"]
    assert "🔍 mm" in plain(st.render(80))[0]
    feed(st, "esc")
    assert st.filter == "" and len(st.visible()) == 3
    assert feed(st, "esc") == "cancel"


def test_number_jump() -> None:
    st = ListState("Pick", rows(*[f"h{i}" for i in range(1, 13)]))
    feed(st, "1", "2")
    assert st.result() == "h12"
    assert "#12" in plain(st.render(80))[0]


def test_scroll_shows_position() -> None:
    st = ListState("Pick", rows(*[f"h{i:02d}" for i in range(30)]), height=10)
    feed(st, *["down"] * 20)
    lines = plain(st.render(80))
    assert any("21)  h20" in ln for ln in lines)
    assert "[21/30]" in lines[-1]
    assert not any(" 1)  h00" in ln for ln in lines)


def test_click_picks_row() -> None:
    st = ListState("Pick", rows("alpha", "beta"))
    assert feed(st, ("click", 4)) == "done"  # rows start on screen line 3
    assert st.result() == "beta"
    assert feed(st, ("click", 9)) is None  # below the list


def test_checklist_space_and_all() -> None:
    st = ListState("Hosts", rows("a", "b", "c"), multi=True)
    feed(st, "down", "space")
    assert st.result() == ["b"]
    assert "[x] b" in "\n".join(plain(st.render(80)))
    feed(st, "ctrl-a")
    assert st.result() == ["a", "b", "c"]
    feed(st, "ctrl-a")
    assert st.result() == []
    assert feed(st, "enter") == "done"  # nothing ticked is a valid answer


def test_checklist_space_does_not_filter_in_select() -> None:
    st = ListState("Pick", [Row(1, "two words"), Row(2, "other")])
    feed(st, "o", "space", "w")
    assert [st.rows[i].label for i in st.visible()] == ["two words"]


def test_text_state() -> None:
    st = TextState("Key", secret=True)
    feed(st, "s", "k", "x", "backspace")
    assert st.value == "sk"
    assert plain(st.render(80))[2].endswith("••")
    assert feed(st, "enter") == "done"
    assert feed(TextState("x"), "esc") == "cancel"


def test_rows_fit_width() -> None:
    st = ListState("Pick", [Row(1, "x" * 50, "y" * 200)])
    assert all(len(ln) <= 80 for ln in plain(st.render(80)))
