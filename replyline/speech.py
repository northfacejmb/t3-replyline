"""Turn a markdown reply into text that sounds right, split into sentences."""

from __future__ import annotations

import re

UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE)
URL = re.compile(r"https?://\S+")
HEX = re.compile(r"\b[0-9a-f]{12,}\b", re.IGNORECASE)
CODE_FENCE = re.compile(r"```.*?```", re.DOTALL)


def clean_markdown(text: str) -> str:
    """Strip markdown so TTS reads it naturally. Idempotent; safe on a whole reply or one chunk."""
    if not text:
        return ""
    text = CODE_FENCE.sub(" — code omitted — ", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)  # inline code
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)  # images -> alt
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)  # links -> text
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.MULTILINE)  # headers
    text = re.sub(r"^\s*>+\s?", "", text, flags=re.MULTILINE)  # blockquotes
    text = re.sub(r"^\s*([-*_])(?:\s*\1){2,}\s*$", "", text, flags=re.MULTILINE)  # rules
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.MULTILINE)  # bullets
    text = re.sub(r"^\s*\d+\.\s+", "", text, flags=re.MULTILINE)  # numbered list markers
    text = re.sub(r"\*\*\*([^*]+)\*\*\*", r"\1", text)  # bold italic
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)  # bold
    text = re.sub(r"\*([^*\n]+)\*", r"\1", text)  # italic
    text = re.sub(r"__([^_]+)__", r"\1", text)  # bold (underscore)
    return text.strip()


def _code_span(m: re.Match) -> str:
    """Inline code: keep short words, shorten paths to their file name, drop the rest."""
    s = m.group(1).strip()
    if URL.match(s) or UUID.search(s) or HEX.search(s):
        return ""
    if "/" in s and " " not in s:
        return s.rstrip("/").rsplit("/", 1)[-1]
    if len(s) > 40 or re.search(r"[{}();=<>|$\\]", s):
        return ""
    return s


def speech_text(md: str) -> str:
    """Markdown reply -> plain spoken text (no URLs, ids, hashes or code)."""
    md = re.sub(r"`([^`\n]+)`", _code_span, md)
    md = URL.sub("a link", md)
    md = UUID.sub("", md)
    md = HEX.sub("", md)
    text = clean_markdown(md)
    text = re.sub(r"\(\s*\)", "", text)
    return re.sub(r"[ \t]{2,}", " ", text).strip()


def sentences(text: str) -> list[str]:
    """Synthesis chunks: whole sentences, but a long first one loses its opening clause so audio starts sooner."""
    parts = [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]
    if not parts:
        return []
    first = parts[0]
    if len(first) > 60:
        m = re.match(r"(.{15,60}?[,;:])\s+(.+)", first)
        if m:
            return [m.group(1), m.group(2), *parts[1:]]
    return parts


def timing(text: str, timeline: list[dict]) -> list[dict]:
    """Per sentence: text, whether it starts a paragraph, and (once spoken) start t / duration d."""
    out, cur = [], 0
    for i, c in enumerate(sentences(text) if text else []):
        at = text.find(c, cur)
        para = i > 0 and at >= 0 and "\n" in text[cur:at]
        cur = at + len(c) if at >= 0 else cur
        item: dict = {"text": c, "p": para}
        if i < len(timeline):
            item.update(timeline[i])
        out.append(item)
    return out
