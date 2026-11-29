"""Turn raw PDF paragraphs into clean transcript text."""
from __future__ import annotations

import re
import unicodedata
from collections import Counter

_PAGE_NO = re.compile(r"^\s*(?:page\s*)?\d{1,3}(?:\s*(?:of|/)\s*\d{1,3})?\s*$", re.I)
_DIGITS = re.compile(r"\d+")
_ENDS_SENTENCE = re.compile(r"[.?!:;\"”’)\]]$")
_ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\ufeff\u00ad"), None)

EDGE_LINES = 3  # headers/footers live in the first / last few blocks of a page


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_ZERO_WIDTH)
    return re.sub(r"[ \t\u00a0]+", " ", text).strip()


def block_to_paragraph(block_text: str) -> str:
    """Join the hard-wrapped lines of one PDF text block, repairing end-of-line hyphenation."""
    out = ""
    for raw in block_text.splitlines():
        line = normalise(raw)
        if not line:
            continue
        if out.endswith("-") and line[:1].islower():
            out = out[:-1] + line
        else:
            out = f"{out} {line}" if out else line
    return out


def _fingerprint(s: str) -> str:
    return _DIGITS.sub("#", s.lower())


def drop_page_furniture(pages: list[list[str]]) -> list[list[str]]:
    """Remove page numbers and headers/footers that repeat across pages.

    Only the first/last few blocks of each page are candidates, so a speaker label such as
    "Moderator:" in the body is never mistaken for a running header.
    """
    n = len(pages)

    def edges(paras: list[str]) -> set[int]:
        return set(range(min(EDGE_LINES, len(paras)))) | set(range(max(0, len(paras) - EDGE_LINES), len(paras)))

    repeated: set[str] = set()
    if n >= 3:
        counts: Counter[str] = Counter()
        for paras in pages:
            counts.update({_fingerprint(paras[i]) for i in edges(paras)})
        threshold = max(3, int(n * 0.4))
        repeated = {fp for fp, c in counts.items() if c >= threshold}

    cleaned = []
    for paras in pages:
        edge = edges(paras)
        keep = []
        for i, p in enumerate(paras):
            if _PAGE_NO.match(p):
                continue
            if i in edge and len(p) <= 140 and not p.endswith(":") and _fingerprint(p) in repeated:
                continue
            keep.append(p)
        cleaned.append(keep)
    return cleaned


def merge_broken_paragraphs(paras: list[str]) -> list[str]:
    """A sentence split by a column or page break continues in a block starting lowercase."""
    out: list[str] = []
    for p in paras:
        if out and p[:1].islower() and not _ENDS_SENTENCE.search(out[-1]):
            out[-1] = f"{out[-1]} {p}"
        else:
            out.append(p)
    return out


def assemble(pages: list[list[str]]) -> str:
    flat = [p for paras in drop_page_furniture(pages) for p in paras if p]
    return "\n\n".join(merge_broken_paragraphs(flat))
