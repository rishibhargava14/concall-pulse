"""The anti-hallucination layer.

The model is asked to quote the transcript for every fact it extracts. We don't trust that:
each quote is checked against the chunk it came from, and every number in a claim must
literally occur in that chunk. Anything that fails is dropped (and counted in `quality`).
"""
from __future__ import annotations

import re
import unicodedata
from typing import Iterable

_WORD = re.compile(r"[a-z0-9]+")
_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
_DIGIT_COMMA = re.compile(r"(?<=\d),(?=\d)")
SHINGLE = 4
MIN_QUOTE_WORDS = 5


def tokens(text: str) -> list[str]:
    # "1,200" must tokenise like "1200", otherwise formatting differences break matching
    return _WORD.findall(_DIGIT_COMMA.sub("", unicodedata.normalize("NFKC", text).lower()))


def numbers(text: str) -> set[float]:
    out: set[float] = set()
    for raw in _NUM.findall(text):
        try:
            out.add(round(float(raw.replace(",", "")), 4))
        except ValueError:
            continue
    return out


class SourceIndex:
    """Searchable view of the text a set of facts must be grounded in."""

    def __init__(self, text: str):
        self._tokens = tokens(text)
        self._joined = " ".join(self._tokens)
        self._shingles = {tuple(self._tokens[i : i + SHINGLE]) for i in range(len(self._tokens) - SHINGLE + 1)}
        self._token_set = set(self._tokens)
        self.numbers = numbers(text)

    def quote_ok(self, quote: str) -> bool:
        words = tokens(quote)
        if len(words) < MIN_QUOTE_WORDS:
            return False
        if " ".join(words) in self._joined:
            return True
        shingles = [tuple(words[i : i + SHINGLE]) for i in range(len(words) - SHINGLE + 1)]
        # tolerate small OCR / whitespace differences, not paraphrase
        return bool(shingles) and sum(s in self._shingles for s in shingles) / len(shingles) >= 0.85

    def numbers_ok(self, *claims: str, extra: Iterable[float] = ()) -> bool:
        allowed = self.numbers | set(extra)
        return all(numbers(c) <= allowed for c in claims)

    def name_ok(self, name: str) -> bool:
        parts = [t for t in tokens(name) if len(t) > 2]
        return bool(parts) and all(p in self._token_set for p in parts)


def jaccard(a: str, b: str) -> float:
    sa, sb = set(tokens(a)), set(tokens(b))
    return len(sa & sb) / len(sa | sb) if sa | sb else 0.0
