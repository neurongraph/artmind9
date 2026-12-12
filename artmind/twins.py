"""Undated occasion twins (P7b): an undated or coarser-dated occasion that another document dates is
linked to its dated twin with `SAME_AS` (member -> canonical), a `mode: link` group in `same_as.yaml`.

Plan `docs/superpowers/plans/2026-12-12-schema-led-extraction-p7b-undated-twins.md`.
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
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


# ── evidence and decisions (design note 3) ──────────────────────────────────────────

#: A name this similar (token Jaccard) with a shared who/where target is strong evidence.
STRONG_NAME = 0.8
#: A name this similar is enough for a proposal.
PROPOSE_NAME = 0.3

_WORD_RE = re.compile(r"[a-z0-9]+")


def _words(text: str) -> set[str]:
    return set(_WORD_RE.findall((text or "").casefold()))


def name_similarity(a: str, b: str) -> float:
    """Token-set Jaccard of two names (case folded, stopwords and digits kept; no embedding call)."""
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / len(wa | wb)


def _norm(value) -> str:
    return str(value).strip().casefold()


@dataclass(frozen=True)
class Decision:
    action: str  # "link" | "propose" | "none"
    canonical: dict | None = None
    evidence: dict = field(default_factory=dict)
    ambiguous: int = 0


def _date_of(row: dict) -> str:
    return str(row.get("valid_from") or row.get("token") or "")[:10]


def score(member: dict, candidate: dict) -> dict | None:
    """The evidence for `member` being a twin of the dated `candidate`; None when a required condition
    fails (not the same row, either already linked, the candidate undated, or the member's date not
    strictly containing the candidate's)."""
    if member["_id"] == candidate["_id"] or member.get("linked") or candidate.get("linked"):
        return None
    ctoken = candidate.get("token")
    if not ctoken:
        return None
    mtoken = member.get("token")
    if mtoken is not None and not token_contains(mtoken, ctoken):
        return None
    values = differ = 0
    mprops, cprops = member.get("props") or {}, candidate.get("props") or {}
    for key in mprops.keys() & cprops.keys():
        if mprops[key] is None or cprops[key] is None:
            continue
        if _norm(mprops[key]) == _norm(cprops[key]):
            values += 1
        else:
            differ += 1
    doc_dates = [str(d)[:10] for d in member.get("doc_dates") or [] if d]
    cdate = _date_of(candidate)
    return {
        "after_document": bool(doc_dates and cdate and cdate > max(doc_dates)),
        "who_where": bool(set(member.get("who_where") or []) & set(candidate.get("who_where") or [])),
        "values": values, "values_differ": differ,
        "name": round(name_similarity(member["name"], candidate["name"]), 3),
        "name_exact": _norm(member["name"]) == _norm(candidate["name"]),
        "about": bool(set(member.get("about") or []) & set(candidate.get("about") or [])),
    }


def _strong(ev: dict) -> bool:
    return bool((ev["who_where"] and ev["values"] >= 1) or ev["name_exact"]
                or (ev["name"] >= STRONG_NAME and ev["who_where"]))


def _worth_proposing(ev: dict) -> bool:
    return bool(_strong(ev) or ev["name"] >= PROPOSE_NAME or (ev["who_where"] and ev["values"] >= 1))


def decide(member: dict, dated: list[dict]) -> Decision:
    """Link, propose or leave `member` alone (design note 3).

    A candidate with a differing declared value is dropped. A unique, strong candidate dated no later
    than the member's document links; a strong one dated after it is only proposed (a header date can
    be older than its content). With several candidates the best by (values, who/where, name) is proposed
    and the rest counted in `ambiguous`."""
    scored = []
    for candidate in dated:
        ev = score(member, candidate)
        if ev is not None and ev["values_differ"] == 0:
            scored.append((candidate, ev))
    if not scored:
        return Decision("none")
    if len(scored) == 1:
        candidate, ev = scored[0]
        if _strong(ev) and not ev["after_document"]:
            return Decision("link", candidate, ev)
    worth = [(c, e) for c, e in scored if _worth_proposing(e)]
    if not worth:
        return Decision("none")
    best, ev = max(worth, key=lambda x: (x[1]["values"], x[1]["who_where"], x[1]["name"], x[0]["key"]))
    return Decision("propose", best, ev, ambiguous=len(scored) - 1)
