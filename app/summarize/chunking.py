from __future__ import annotations

import re

_SENTENCE = re.compile(r"(?<=[.?!])\s+")


def chunk_text(text: str, max_chars: int, overlap: int) -> list[str]:
    """Split on paragraph (speaker-turn) boundaries into chunks of at most ~max_chars.

    Each new chunk re-opens with up to `overlap` characters of trailing paragraphs from
    the previous one, so a question that straddles a boundary is still seen whole.
    """
    paras: list[str] = []
    for p in text.split("\n\n"):
        paras.extend(_split_long(p, max_chars))

    chunks: list[list[str]] = []
    cur: list[str] = []
    size = 0
    fresh = 0  # paragraphs added since this chunk started, i.e. not carried over as overlap
    for p in paras:
        if fresh and size + len(p) > max_chars:
            chunks.append(cur)
            cur = _tail(cur, overlap)
            size, fresh = sum(len(x) + 2 for x in cur), 0
        cur.append(p)
        size += len(p) + 2
        fresh += 1
    if fresh:
        chunks.append(cur)
    return ["\n\n".join(c) for c in chunks]


def _tail(paras: list[str], overlap: int) -> list[str]:
    tail: list[str] = []
    total = 0
    for p in reversed(paras):
        if total + len(p) > overlap:
            break
        tail.insert(0, p)
        total += len(p)
    return tail


def _split_long(paragraph: str, max_chars: int) -> list[str]:
    if len(paragraph) <= max_chars:
        return [paragraph]
    out, cur = [], ""
    for sentence in _SENTENCE.split(paragraph):
        if cur and len(cur) + len(sentence) > max_chars:
            out.append(cur)
            cur = ""
        cur = f"{cur} {sentence}".strip()
    if cur:
        out.append(cur)
    return out
