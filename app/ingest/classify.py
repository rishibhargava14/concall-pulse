"""Decide whether an announcement is a concall transcript.

The exchanges file hundreds of announcements a day. Concall-related ones sit under
"Analysts/Institutional Investor Meet/Con. Call Updates", but that bucket also holds
meeting intimations, presentations, and audio links, so the category alone is not enough.
Headlines are free text and vary a lot, so this is deliberately keyword-based and
easy to extend; tests/test_classify.py pins the behaviour.
"""
from __future__ import annotations

import re
from enum import Enum

from .types import Announcement


class Kind(str, Enum):
    TRANSCRIPT = "transcript"
    AUDIO = "audio_only"   # recording filed, transcript not up yet
    OTHER = "other"


_CONCALL = re.compile(
    r"con(?:ference)?\.?\s*call|concall|earnings?\s+call|analysts?|investor\s+(?:meet|call)", re.I
)
_TRANSCRIPT = re.compile(r"transcripts?", re.I)
# "transcript will be uploaded", "transcript to be made available" ...
_PENDING = re.compile(
    r"transcripts?\s+(?:will|shall|would|is\s+to|are\s+to|to)\s+be|will\s+be\s+(?:made\s+)?(?:available|uploaded)", re.I
)
_AUDIO = re.compile(r"audio|recording|webcast|video", re.I)


def classify(a: Announcement) -> Kind:
    blob = a.blob
    mentions_transcript = bool(_TRANSCRIPT.search(blob))
    pending = bool(_PENDING.search(blob))

    if mentions_transcript and not pending and a.attachment_urls:
        return Kind.TRANSCRIPT
    if _CONCALL.search(blob) and (pending or (_AUDIO.search(blob) and not mentions_transcript)):
        return Kind.AUDIO
    return Kind.OTHER
