"""The first words of each document, and the combined summary kept with a knowledge base.

Each document contributes only its first `WORDS_PER_DOCUMENT` words. The summary joins those
excerpts in the order the documents were loaded. It is capped at `SUMMARY_CHARS`, which is also
the longest text the chunk preview accepts, so the preview can always show all of it.
"""

import re

WORDS_PER_DOCUMENT = 500
SUMMARY_CHARS = 8000
MIN_SHARE = 400
# Chunks fetched from the index when a document has no stored excerpt. At the smallest chunk size
# (100 characters) 80 chunks are about 8000 characters, more than 500 words.
BACKFILL_CHUNKS = 80

_WORD = re.compile(r"\S+")


def clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def first_words(text: str, count: int = WORDS_PER_DOCUMENT) -> str:
    """The text up to the end of its `count`-th word, keeping its paragraphs."""
    text = clean(text)
    seen = 0
    for match in _WORD.finditer(text):
        seen += 1
        if seen == count:
            return text[: match.end()]
    return text


def trim(text: str, limit: int) -> str:
    """At most `limit` characters, cut at a word boundary."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    boundary = max(cut.rfind(" "), cut.rfind("\n"))
    return (cut[:boundary] if boundary > 0 else cut).rstrip()


def combine(excerpts: list[tuple[str, str]]) -> tuple[str, list[str]]:
    """Join (file name, excerpt) pairs, oldest first, into the summary and the names it used.

    The budget is shared evenly, but each document gets at least `MIN_SHARE` characters. When
    that does not fit them all, the newest documents are kept.
    """
    present = [(name, excerpt) for name, excerpt in excerpts if excerpt.strip()]
    if not present:
        return "", []
    share = max(MIN_SHARE, SUMMARY_CHARS // len(present))
    chosen: list[tuple[str, str]] = []
    used = 0
    for name, excerpt in reversed(present):
        part = trim(excerpt, share)
        cost = len(part) + (2 if chosen else 0)
        if used + cost > SUMMARY_CHARS:
            break
        chosen.append((name, part))
        used += cost
    chosen.reverse()
    return "\n\n".join(part for _, part in chosen), [name for name, _ in chosen]


def from_chunks(chunks: list[dict]) -> str:
    """Rebuild the start of a document from its stored chunks, using their character offsets.

    Neighbouring chunks overlap, so each chunk adds only the part past what is already covered.
    """
    text = ""
    covered = 0
    for chunk in sorted(chunks, key=lambda item: item["chunk_index"]):
        start, end, piece = chunk.get("char_start"), chunk.get("char_end"), chunk.get("text", "")
        if start is None or end is None or not piece:
            continue
        if start > covered:
            text += "\n\n" if text else ""
        elif start < covered:
            piece = piece[min(len(piece), covered - start) :]
        text += piece
        covered = max(covered, end)
        if len(_WORD.findall(text)) >= WORDS_PER_DOCUMENT:
            break
    return first_words(text)
