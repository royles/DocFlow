"""Rewrite the citation marks models write into the plain [n] form the chat turns into links.

Models trained on other tools often cite as 【2】, 【2†source】, ［2］, [Passage 2], [Source 2, 3]
or [2-4]. Each becomes [2] or [2, 3, 4]; anything that is not a passage number is left alone.
"""

import re

_OPEN = "[【［〔〖"
_CLOSE = "]】］〕〗"
_MARK = re.compile(
    rf"[{re.escape(_OPEN)}]\s*(?:(?:passage|passages|source|sources|ref|chunk)s?\s*)?"
    r"(\d+(?:\s*(?:[,;–\-]|and)\s*\d+)*)"
    r"(?:\s*†[^\]】］〕〗\n]*)?"
    rf"\s*[{re.escape(_CLOSE)}]",
    re.IGNORECASE,
)
_RANGE_LIMIT = 20


def _numbers(spec: str) -> list[int]:
    out: list[int] = []
    for part in re.split(r"\s*(?:[,;]|and)\s*", spec):
        bounds = re.split(r"\s*[–\-]\s*", part)
        if len(bounds) == 2 and bounds[0].isdigit() and bounds[1].isdigit():
            low, high = int(bounds[0]), int(bounds[1])
            if low <= high and high - low < _RANGE_LIMIT:
                out.extend(range(low, high + 1))
                continue
        out.extend(int(value) for value in bounds if value.isdigit())
    return list(dict.fromkeys(out))


def normalise(text: str) -> str:
    return _MARK.sub(lambda match: "[" + ", ".join(str(n) for n in _numbers(match.group(1))) + "]", text or "")
