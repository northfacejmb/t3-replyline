"""A small full-screen picker in the style of `cdb`: numbered rows, arrows, # jump, type to filter, mouse.

Stdlib only. The state classes (`ListState`, `TextState`) are pure, so tests feed them keys and read
the rendered lines without a terminal. `select`, `checklist`, `confirm` and `text` need a TTY.
"""

from __future__ import annotations

import os
import re
import select as _select
import shutil
import sys
import termios
import tty
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Self

BOLD, DIM, REV, OFF = "\x1b[1m", "\x1b[2m", "\x1b[7m", "\x1b[0m"
CYAN, YELLOW, GREEN, RED = "\x1b[36m", "\x1b[33m", "\x1b[32m", "\x1b[31m"
HEADER_LINES = 2  # title line + blank line; rows start on screen line 3
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


class Cancelled(Exception):
    pass


@dataclass
class Row:
    value: Any
    label: str
    detail: str = ""


# ---- keys -------------------------------------------------------------------------------------------

_CSI = {"A": "up", "B": "down", "C": "right", "D": "left", "H": "home", "F": "end", "Z": "shift-tab"}
_CTRL = {"\r": "enter", "\n": "enter", "\t": "tab", "\x7f": "backspace", "\x08": "backspace", "\x03": "ctrl-c"}
_CTRL.update({"\x01": "ctrl-a", "\x04": "ctrl-d", "\x15": "ctrl-u", " ": "space"})
_MOUSE = re.compile(r"\x1b\[<(\d+);(\d+);(\d+)([Mm])")


def parse_keys(data: str) -> list[str | tuple[str, int]]:
    """Terminal input -> keys. Mouse: ("click", screen_line), "wheel-up", "wheel-down". Text: the char."""
    out: list[str | tuple[str, int]] = []
    i = 0
    while i < len(data):
        c = data[i]
        if c == "\x1b":
            m = _MOUSE.match(data, i)
            if m:
                b, y, kind = int(m.group(1)), int(m.group(3)), m.group(4)
                if kind == "M" and b == 0:
                    out.append(("click", y))
                elif b == 64:
                    out.append("wheel-up")
                elif b == 65:
                    out.append("wheel-down")
                i = m.end()
                continue
            if data[i + 1 : i + 2] in ("[", "O") and i + 2 < len(data):
                j = i + 2
                while j < len(data) and not data[j].isalpha() and data[j] != "~":
                    j += 1
                out.append(_CSI.get(data[j : j + 1], "unknown") if j < len(data) else "unknown")
                i = j + 1
                continue
            out.append("esc")
            i += 1
            continue
        out.append(_CTRL.get(c, c if c.isprintable() else "unknown"))
        i += 1
    return out


# ---- list picker state --------------------------------------------------------------------------------


def _fit(s: str, n: int) -> str:
    return s if len(s) <= n else s[: max(n - 1, 0)] + "…"


@dataclass
class ListState:
    title: str
    rows: list[Row]
    multi: bool = False
    checked: set[int] = field(default_factory=set)  # indexes into rows
    idx: int = 0  # index into visible()
    scroll: int = 0
    filter: str = ""
    jump: str = ""
    height: int = 24
    short: bool = False  # Yes/No: no filter or jump hints

    def visible(self) -> list[int]:
        f = self.filter.lower()
        return [i for i, r in enumerate(self.rows) if f in f"{r.label} {r.detail}".lower()]

    def page(self) -> int:
        return max(self.height - HEADER_LINES - 2, 1)

    def _clamp(self) -> None:
        n = len(self.visible())
        self.idx = min(max(self.idx, 0), max(n - 1, 0))
        page = self.page()
        self.scroll = min(self.scroll, self.idx)
        if self.idx >= self.scroll + page:
            self.scroll = self.idx - page + 1
        self.scroll = max(min(self.scroll, max(n - page, 0)), 0)

    def current(self) -> int | None:
        vis = self.visible()
        return vis[self.idx] if vis else None

    def toggle(self, i: int | None) -> None:
        if i is not None:
            self.checked ^= {i}

    def handle(self, key: str | tuple[str, int]) -> str | None:
        """Apply one key. Returns "done", "cancel" or None."""
        n = len(self.visible())
        if isinstance(key, tuple):  # ("click", line)
            pos = self.scroll + key[1] - HEADER_LINES - 1
            if 0 <= pos < n:
                self.idx = pos
                if self.multi:
                    self.toggle(self.current())
                else:
                    return "done"
            return None
        if key in ("up", "wheel-up", "shift-tab"):
            self.idx = (self.idx - 1) % n if key == "shift-tab" and n else self.idx - 1
        elif key in ("down", "wheel-down", "tab"):
            self.idx = (self.idx + 1) % n if key == "tab" and n else self.idx + 1
        elif key == "home":
            self.idx = 0
        elif key == "end":
            self.idx = n - 1
        elif key == "enter":
            if self.multi or n:
                return "done"
        elif key == "ctrl-c":
            return "cancel"
        elif key == "esc":
            if self.jump:
                self.jump = ""
            elif self.filter:
                self.filter, self.idx = "", 0
            else:
                return "cancel"
        elif key == "backspace":
            if self.jump:
                self.jump = self.jump[:-1]
            elif self.filter:
                self.filter, self.idx = self.filter[:-1], 0
        elif key == "space" and self.multi:
            self.toggle(self.current())
        elif key == "ctrl-a" and self.multi:
            vis = set(self.visible())
            self.checked = self.checked - vis if vis <= self.checked else self.checked | vis
        elif len(key) == 1 and key.isdigit() and not self.filter:
            self.jump += key
            want = int(self.jump) - 1
            if 0 <= want < n:
                self.idx = want
        elif key == "space" or (len(key) == 1 and key.isprintable()):
            self.jump = ""
            self.filter += " " if key == "space" else key
            self.idx = 0
        self._clamp()
        return None

    def render(self, width: int) -> list[str]:
        self._clamp()
        vis = self.visible()
        head = f"{BOLD}  ◆ {self.title}{OFF}  "
        if self.jump:
            head += f"{CYAN}#{self.jump}{OFF}  {DIM}(Enter){OFF}"
        elif self.filter:
            head += f"{YELLOW}🔍 {self.filter}{OFF}  {DIM}({len(vis)} match{'es' if len(vis) != 1 else ''}){OFF}"
        else:
            act = "Space tick  ·  ^A all  ·  Enter go" if self.multi else "Enter pick"
            full = "" if self.short else "↑↓  ·  # jump  ·  type to filter  ·  "
            for keys in (full + act + "  ·  Esc cancel", act + "  ·  Esc cancel", ""):
                if len(self.title) + len(keys) + 8 <= width:
                    head += f"{DIM}{keys}{OFF}"
                    break
        lines = [head, ""]
        labels = max((len(self.rows[i].label) for i in vis), default=0)
        col = min(max(labels, 12), 32)
        for pos in range(self.scroll, min(self.scroll + self.page(), len(vis))):
            r = self.rows[vis[pos]]
            box = ("[x] " if vis[pos] in self.checked else "[ ] ") if self.multi else ""
            label = _fit(r.label, col).ljust(col)
            room = max(width - col - len(box) - 12, 0)
            detail = _fit(r.detail, room)
            if pos == self.idx:
                lines.append(f"{REV}  {pos + 1:3d})  {box}{label}  {detail} {OFF}")
            else:
                tick = f"{GREEN}{box}{OFF}" if box.startswith("[x") else f"{DIM}{box}{OFF}"
                lines.append(f"  {DIM}{pos + 1:3d}){OFF}  {tick}{label}  {DIM}{detail}{OFF}")
        if not vis:
            lines.append(f"  {DIM}no match{OFF}")
        lines.append("")
        foot = []
        if len(vis) > self.page():
            foot.append(f"[{self.idx + 1}/{len(vis)}]")
        if self.multi:
            foot.append(f"{len(self.checked)} ticked")
        lines.append(f"{DIM}  {'  ·  '.join(foot)}{OFF}" if foot else "")
        return lines

    def result(self) -> Any:
        if self.multi:
            return [self.rows[i].value for i in sorted(self.checked)]
        i = self.current()
        return None if i is None else self.rows[i].value


@dataclass
class TextState:
    title: str
    value: str = ""
    secret: bool = False
    hint: str = ""

    def handle(self, key: str | tuple[str, int]) -> str | None:
        if key == "enter":
            return "done"
        if key in ("esc", "ctrl-c"):
            return "cancel"
        if key == "backspace":
            self.value = self.value[:-1]
        elif key == "ctrl-u":
            self.value = ""
        elif key == "space":
            self.value += " "
        elif isinstance(key, str) and len(key) == 1 and key.isprintable():
            self.value += key
        return None

    def render(self, width: int) -> list[str]:
        shown = "•" * len(self.value) if self.secret else self.value
        keys = "Enter ok  ·  ^U clear  ·  Esc cancel"
        head = f"{BOLD}  ◆ {self.title}{OFF}" + (f"  {DIM}{keys}{OFF}" if len(self.title) + 50 <= width else "")
        lines = [head, "", f"  {CYAN}›{OFF} {shown}"]
        if self.hint:
            lines += ["", f"  {DIM}{_fit(self.hint, width - 4)}{OFF}"]
        return lines


# ---- terminal ---------------------------------------------------------------------------------------


class Screen:
    """Alternate screen, cbreak input, SGR mouse. Always restores the terminal."""

    def __init__(self, mouse: bool = True, cursor: bool = False) -> None:
        self.fd = sys.stdin.fileno()
        self.mouse = mouse
        self.cursor = cursor
        self.saved: list | None = None

    def __enter__(self) -> Self:
        self.saved = termios.tcgetattr(self.fd)
        tty.setcbreak(self.fd)
        new = termios.tcgetattr(self.fd)
        new[3] &= ~termios.ISIG  # Ctrl-C arrives as a key, so we restore cleanly
        termios.tcsetattr(self.fd, termios.TCSADRAIN, new)
        self._out(
            "\x1b[?1049h" + ("" if self.cursor else "\x1b[?25l") + ("\x1b[?1000h\x1b[?1006h" if self.mouse else "")
        )
        return self

    def __exit__(self, *exc: object) -> None:
        self._out("\x1b[?1000l\x1b[?1006l\x1b[?25h\x1b[?1049l")
        if self.saved is not None:
            termios.tcsetattr(self.fd, termios.TCSADRAIN, self.saved)

    def _out(self, s: str) -> None:
        sys.stdout.write(s)
        sys.stdout.flush()

    def size(self) -> tuple[int, int]:
        s = shutil.get_terminal_size((80, 24))
        return s.columns, s.lines

    def draw(self, lines: Sequence[str], cursor_at: tuple[int, int] | None = None) -> None:
        body = "\x1b[H\x1b[J" + "\r\n".join(lines)
        if cursor_at:
            body += f"\x1b[{cursor_at[0]};{cursor_at[1]}H"
        self._out(body)

    def read_keys(self, timeout: float | None = None) -> list[str | tuple[str, int]]:
        """Keys that arrived within `timeout` seconds (None: wait for at least one)."""
        ready, _, _ = _select.select([self.fd], [], [], timeout)
        if not ready:
            return []
        data = os.read(self.fd, 1024)
        while b"\x1b" in data:  # escape sequences can arrive split; Esc alone waits 50 ms
            more, _, _ = _select.select([self.fd], [], [], 0.05)
            if not more:
                break
            data += os.read(self.fd, 1024)
        return parse_keys(data.decode(errors="ignore"))


@contextmanager
def screen(mouse: bool = True, cursor: bool = False) -> Iterator[Screen]:
    with Screen(mouse=mouse, cursor=cursor) as s:
        yield s


def _loop(state: ListState | TextState, cursor: bool = False) -> Any:
    with screen(mouse=isinstance(state, ListState), cursor=cursor) as s:
        while True:
            w, h = s.size()
            if isinstance(state, ListState):
                state.height = h
                s.draw(state.render(w))
            else:
                lines = state.render(w)
                s.draw(lines, cursor_at=(3, len(ANSI.sub("", lines[2])) + 1))
            for k in s.read_keys():
                got = state.handle(k)
                if got == "cancel":
                    raise Cancelled
                if got == "done":
                    return state


def _echo(title: str, answer: str) -> None:
    print(f"  {GREEN}✓{OFF} {title}: {BOLD}{answer}{OFF}", flush=True)


def select(title: str, rows: list[Row], default: Any = None, short: bool = False) -> Any:
    st = ListState(title, rows, short=short)
    for i, r in enumerate(rows):
        if r.value == default:
            st.idx = i
    out = _loop(st).result()
    _echo(title, next(r.label for r in rows if r.value == out))
    return out


def checklist(title: str, rows: list[Row], checked: Sequence[Any] = ()) -> list[Any]:
    st = ListState(title, rows, multi=True, checked={i for i, r in enumerate(rows) if r.value in checked})
    out = _loop(st).result()
    _echo(title, ", ".join(r.label for r in rows if r.value in out) or "none")
    return out


def confirm(title: str, default: bool = True) -> bool:
    return bool(select(title, [Row(True, "Yes"), Row(False, "No")], default=default, short=True))


def text(title: str, default: str = "", secret: bool = False, hint: str = "") -> str:
    out = _loop(TextState(title, default, secret, hint), cursor=True).value
    _echo(title, "•" * min(len(out), 8) if secret else out or "(empty)")
    return out
