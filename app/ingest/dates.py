from __future__ import annotations

from datetime import datetime
from typing import Optional

_FORMATS = (
    "%d-%b-%Y %H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S.%f",
    "%Y-%m-%dT%H:%M:%S",
    "%d-%b-%Y",
    "%Y-%m-%d",
    "%d %b %Y %H:%M:%S",
)


def parse_exchange_datetime(value: object) -> Optional[datetime]:
    """Exchange feeds use a handful of date formats; try them all, return None if none fit."""
    if not value:
        return None
    text = str(value).strip()
    for fmt in _FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None
