"""An occasion's `when` (spec 2026-12-10 §8.1, decision C6): the phrase as written, resolved by
code first -- absolute forms through `temporal.parse_valid`, a fixed set of relative patterns
against the document's anchor date -- else the model's own resolution, marked `model`. English
words by default, overridable per schema (`temporal.relative_words`)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from artmind.temporal import parse_valid

DEFAULT_WORDS: dict[str, tuple[str, ...]] = {
    "today": ("today", "tonight", "this morning", "this evening", "this afternoon"),
    "yesterday": ("yesterday",),
    "tomorrow": ("tomorrow",),
    "last": ("last", "previous"),
    "next": ("next", "coming"),
    "this": ("this",),
    "ago": ("ago", "earlier", "before"),
    "later": ("later", "after"),
    "in": ("in",),
    "on": ("on",),
    "day": ("day", "days"),
    "week": ("week", "weeks"),
    "month": ("month", "months"),
    "year": ("year", "years"),
    "weekdays": ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"),
    "months": ("january", "february", "march", "april", "may", "june", "july", "august",
               "september", "october", "november", "december"),
    "numbers": ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
                "eleven", "twelve"),
    "ordinals": ("st", "nd", "rd", "th"),
}

#: Counts above this are not a date anyone wrote; the phrase stays undated.
MAX_COUNT = 10000


@dataclass(frozen=True)
class When:
    phrase: str
    valid_from: str | None
    valid_to: str | None
    precision: str
    time_of_day: str | None
    source: str  # "phrase" (code), "model", or "" (undated)

    def to_json(self) -> dict:
        return dict(self.__dict__)


def relative_words(schema: dict | None) -> dict[str, tuple[str, ...]]:
    """DEFAULT_WORDS with the schema's `temporal.relative_words` lists replacing whole keys."""
    words = dict(DEFAULT_WORDS)
    override = ((schema or {}).get("temporal") or {}).get("relative_words") if isinstance(schema, dict) else None
    if isinstance(override, dict):
        for key, value in override.items():
            if key in words and isinstance(value, list):
                cleaned = tuple(str(v).strip().casefold() for v in value if str(v).strip())
                if cleaned:
                    words[key] = cleaned
    return words


def _undated(phrase: str) -> When:
    return When(phrase, None, None, "none", None, "")


def _day(d: date, phrase: str) -> When:
    return When(phrase, d.isoformat(), None, "day", None, "phrase")


def _month_start(year: int, month: int) -> date:
    year += (month - 1) // 12
    return date(year, (month - 1) % 12 + 1, 1)


def _count(token: str, words) -> int | None:
    if token.isdigit():
        return int(token)
    return words["numbers"].index(token) + 1 if token in words["numbers"] else None


def _alt(words, key) -> str:
    return "|".join(re.escape(w) for w in sorted(words[key], key=len, reverse=True))


def _relative(text: str, anchor: date, words) -> When | None:
    """Relative and year-less phrases against `anchor`. Weeks start on Monday, so "this Monday"
    said on a Sunday is the Monday six days back. A bare month ("in December") takes the
    anchor's year: code does not judge tense. "last/next <month>" is the most recent month
    strictly before / next strictly after the anchor's month. A year-less day ("3 March",
    "Monday 3 March", weekday ignored) takes the anchor's year."""
    phrase = text
    t = " ".join(text.casefold().split())
    if t in words["today"]:
        return _day(anchor, phrase)
    if t in words["yesterday"]:
        return _day(anchor - timedelta(days=1), phrase)
    if t in words["tomorrow"]:
        return _day(anchor + timedelta(days=1), phrase)
    unit = rf"(?P<unit>{_alt(words, 'day')}|{_alt(words, 'week')}|{_alt(words, 'month')}|{_alt(words, 'year')})"
    num = rf"(?P<n>\d+|{_alt(words, 'numbers')})"
    m = re.fullmatch(rf"{num} {unit} (?P<dir>{_alt(words, 'ago')}|{_alt(words, 'later')})", t) \
        or re.fullmatch(rf"(?P<dir>{_alt(words, 'in')}) {num} {unit}", t)
    if m:
        n = _count(m["n"], words)
        if n is None or n > MAX_COUNT:
            return None
        sign = -1 if m["dir"] in words["ago"] else 1
        u = m["unit"]
        if u in words["day"]:
            return _day(anchor + timedelta(days=sign * n), phrase)
        if u in words["week"]:
            return _day(anchor + timedelta(weeks=sign * n), phrase)
        if u in words["month"]:
            d = _month_start(anchor.year, anchor.month + sign * n)
            return When(phrase, d.isoformat(), None, "month", None, "phrase")
        return When(phrase, date(anchor.year + sign * n, 1, 1).isoformat(), None, "year", None, "phrase")
    wd = rf"(?P<wd>{_alt(words, 'weekdays')})"
    m = re.fullmatch(rf"(?:(?P<rel>{_alt(words, 'last')}|{_alt(words, 'next')}|{_alt(words, 'this')}|{_alt(words, 'on')}) )?{wd}", t)
    if m:
        target = words["weekdays"].index(m["wd"])
        rel = m["rel"]
        if rel in words["next"]:
            delta = (target - anchor.weekday()) % 7 or 7
            return _day(anchor + timedelta(days=delta), phrase)
        if rel in words["this"]:
            return _day(anchor + timedelta(days=target - anchor.weekday()), phrase)
        delta = (anchor.weekday() - target) % 7
        if rel in words["last"]:
            delta = delta or 7
        return _day(anchor - timedelta(days=delta), phrase)
    m = re.fullmatch(rf"(?P<rel>{_alt(words, 'last')}|{_alt(words, 'next')}|{_alt(words, 'this')}) "
                     rf"(?P<unit>{_alt(words, 'week')}|{_alt(words, 'month')}|{_alt(words, 'year')})", t)
    if m:
        sign = -1 if m["rel"] in words["last"] else (1 if m["rel"] in words["next"] else 0)
        if m["unit"] in words["week"]:
            monday = anchor - timedelta(days=anchor.weekday()) + timedelta(weeks=sign)
            return When(phrase, monday.isoformat(), (monday + timedelta(days=7)).isoformat(), "day", None, "phrase")
        if m["unit"] in words["month"]:
            d = _month_start(anchor.year, anchor.month + sign)
            return When(phrase, d.isoformat(), None, "month", None, "phrase")
        return When(phrase, date(anchor.year + sign, 1, 1).isoformat(), None, "year", None, "phrase")
    months = _alt(words, "months")
    day = rf"(?P<d>\d{{1,2}})(?:{_alt(words, 'ordinals')})?"
    skip = rf"(?:(?:{_alt(words, 'weekdays')}),? )?"
    m = re.fullmatch(rf"{skip}{day} (?P<mon>{months})", t) or re.fullmatch(rf"{skip}(?P<mon>{months}) {day}", t)
    if m:
        d = date(anchor.year, words["months"].index(m["mon"]) + 1, int(m["d"]))
        return _day(d, phrase)
    m = re.fullmatch(rf"(?P<rel>{_alt(words, 'last')}|{_alt(words, 'next')}) (?P<mon>{months})", t)
    if m:
        mon = words["months"].index(m["mon"]) + 1
        if m["rel"] in words["last"]:
            year = anchor.year if mon < anchor.month else anchor.year - 1
        else:
            year = anchor.year if mon > anchor.month else anchor.year + 1
        return When(phrase, date(year, mon, 1).isoformat(), None, "month", None, "phrase")
    m = re.fullmatch(rf"(?:{_alt(words, 'in')} )?(?P<mon>{months})", t)
    if m:
        d = date(anchor.year, words["months"].index(m["mon"]) + 1, 1)
        return When(phrase, d.isoformat(), None, "month", None, "phrase")
    return None


def resolve(phrase: str | None, anchor: str | None, *, model_value: str | None = None,
            words: dict | None = None) -> When:
    """The phrase resolved by code (absolute, then relative to `anchor`), else `model_value`
    (marked `model`), else undated (precision `none`, never the document's date)."""
    phrase = str(phrase or "").strip()
    if not phrase:
        return _undated(phrase)
    words = words or DEFAULT_WORDS
    absolute = parse_valid(phrase)
    if absolute is not None:
        return When(phrase, absolute.start, absolute.end, absolute.precision, absolute.time_of_day, "phrase")
    if anchor:
        try:
            found = _relative(phrase, date.fromisoformat(anchor[:10]), words)
        except (ValueError, OverflowError):
            found = None
        if found is not None:
            return found
    model = parse_valid(model_value) if model_value else None
    if model is not None:
        return When(phrase, model.start, model.end, model.precision, model.time_of_day, "model")
    return _undated(phrase)
