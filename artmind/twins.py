"""Undated occasion twins (P7b): an undated or coarser-dated occasion that another document dates is
linked to its dated twin with `SAME_AS` (member -> canonical), a `mode: link` group in `same_as.yaml`.

Plan `docs/superpowers/plans/2026-12-12-schema-led-extraction-p7b-undated-twins.md`.
"""
from __future__ import annotations

import calendar
import re
from datetime import date

_TOKEN_RE = re.compile(r"(?P<y>\d{4})(?:-(?:(?P<m>\d{2})(?:-(?P<d>\d{2}))?|Q(?P<q>[1-4])|H(?P<h>[12])))?")


def token_interval(token: str) -> tuple[date, date] | None:
    """The closed day interval an occasion token (`2026`, `2026-H2`, `2026-Q3`, `2026-07`, `2026-07-02`) covers."""
    match = _TOKEN_RE.fullmatch(token or "")
    if not match:
        return None
    year = int(match["y"])
    try:
        if match["d"]:
            day = date(year, int(match["m"]), int(match["d"]))
            return day, day
        if match["m"]:
            month = int(match["m"])
            return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
        if match["q"]:
            first = 3 * (int(match["q"]) - 1) + 1
            return date(year, first, 1), date(year, first + 2, calendar.monthrange(year, first + 2)[1])
        if match["h"]:
            first = 1 if match["h"] == "1" else 7
            return date(year, first, 1), date(year, first + 5, calendar.monthrange(year, first + 5)[1])
        return date(year, 1, 1), date(year, 12, 31)
    except ValueError:
        return None


def token_contains(outer: str, inner: str) -> bool:
    """True when `outer`'s interval strictly contains `inner`'s as a different token
    (`2026-07` contains `2026-07-02`; equal tokens are an ordinary merge, not a link)."""
    if outer == inner:
        return False
    a, b = token_interval(outer), token_interval(inner)
    return bool(a and b and a[0] <= b[0] and b[1] <= a[1])
