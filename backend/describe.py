"""A title, a short summary and a reference for a document, read from the document itself.

No model is called: the title is the document's own (an HTML or PDF title, a Markdown heading, or
a short opening line), the summary is the first sentences after it, and the reference says where
the document came from. Anything that cannot be found falls back to the file name.
"""

import re
from datetime import datetime
from pathlib import PurePath

TITLE_CHARS = 120
BRIEF_WORDS = 45

_HEADING = re.compile(r"^\s{0,3}#{1,3}\s+(.+?)\s*#*\s*$")
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[\"'(\[]?[A-Z0-9])")


def _clean(text: str) -> str:
    return " ".join(str(text or "").split())


def from_filename(filename: str) -> str:
    stem = PurePath(filename or "").stem
    spaced = re.sub(r"[_\-.]+", " ", stem).strip()
    return (spaced[:1].upper() + spaced[1:]) if spaced else (filename or "Untitled")


def _opening(text: str) -> tuple[str, int]:
    """(a title taken from the opening lines, the index of the line after it), or ("", 0)."""
    lines = text.splitlines()
    for index, line in enumerate(lines[:12]):
        if not line.strip():
            continue
        heading = _HEADING.match(line)
        if heading:
            return _clean(heading.group(1))[:TITLE_CHARS], index + 1
        plain = _clean(line)
        words = plain.split()
        if 1 <= len(words) <= 14 and len(plain) <= TITLE_CHARS and not plain.endswith((".", ",", ";", ":")) and not plain.startswith(("-", "*", "|")):
            return plain, index + 1
        break
    return "", 0


def title_of(filename: str, text: str, declared: str = "") -> str:
    declared = _clean(declared)
    if len(declared) >= 3 and declared.lower() not in {"untitled", "document", "microsoft word - document1"}:
        return declared[:TITLE_CHARS]
    found, _ = _opening(text)
    return found or from_filename(filename)


def brief_of(text: str, title: str = "") -> str:
    """The first sentences after the title, at most `BRIEF_WORDS` words."""
    body = text
    opening, after = _opening(text)
    if opening and (not title or opening == title):
        body = "\n".join(text.splitlines()[after:])
    flat = _clean(re.sub(r"^\s{0,3}#{1,6}\s+", "", body, flags=re.M))
    if not flat:
        return ""
    chosen, count = [], 0
    for sentence in _SENTENCE.split(flat):
        size = len(sentence.split())
        if chosen and count + size > BRIEF_WORDS:
            break
        chosen.append(sentence)
        count += size
        if count >= BRIEF_WORDS // 2:
            break
    out = " ".join(chosen)
    words = out.split()
    if len(words) > BRIEF_WORDS:
        out = " ".join(words[:BRIEF_WORDS]).rstrip(",;:") + "…"
    return out


def reference_of(filename: str, source_url: str = "", author: str = "", loaded: str = "") -> str:
    """Where it came from: its web address, or its file name, with author and the day it was loaded."""
    where = source_url or filename
    parts = [_clean(author)] if _clean(author) else []
    parts.append(where)
    try:
        day = datetime.fromisoformat(loaded.replace("Z", "+00:00")).strftime("%-d %b %Y")
        parts.append(f"loaded {day}")
    except (ValueError, AttributeError):
        pass
    return ", ".join(parts)


def describe(filename: str, text: str, source_url: str = "", declared_title: str = "", author: str = "", loaded: str = "") -> dict:
    title = title_of(filename, text, declared_title)
    return {"title": title, "brief": brief_of(text, title), "reference": reference_of(filename, source_url, author, loaded)}
