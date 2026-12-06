"""Temporal normalization: canonical valid-time / event-time properties.

Non-destructive: original domain-named properties are never touched; canonical
`valid_from`/`valid_to`/`event_at` are additive copies. Idempotent on re-run.
"""
import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from loguru import logger

from artmind.graph_query import expand_domain_family, neo4j_session
from paths import DOMAIN_SCHEMAS_DIR, MARKDOWNS_DIR
from artmind.vault import RELATIVE, vault_ref

_MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July",
                "August", "September", "October", "November", "December"]
#: Month names, full and abbreviated ("Jan", "Sept").
_MONTHS = {
    **{m.lower(): i for i, m in enumerate(_MONTH_NAMES, start=1)},
    **{m[:3].lower(): i for i, m in enumerate(_MONTH_NAMES, start=1)},
    "sept": 9,
}
_ISO_FULL_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")
_ISO_PARTIAL_RE = re.compile(r"^(\d{4})(?:-(\d{2}))?$")
_DMY_RE = re.compile(r"^(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]+)\.?\s+(\d{4})$")
_MDY_RE = re.compile(r"^([A-Za-z]+)\.?\s+(\d{1,2}),?\s+(\d{4})$")
#: A numeric date, 01/01/2026 or 1.4.2025: read day first, as the documents that
#: write it this way do (UK contracts), unless only month-first can be valid.
_NUMERIC_RE = re.compile(r"^(\d{1,2})[/.](\d{1,2})[/.](\d{4})$")
#: Where a date may sit inside a longer value ("September 2025 29 September 2025
#: | 01:15:03 PDT"): each is tried with `parse_iso`, the earliest that reads wins.
_DATE_IN_TEXT = re.compile(
    r"\b\d{4}-\d{2}-\d{2}\b"
    r"|\b\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]+\s+\d{4}\b"
    r"|\b[A-Za-z]+\s+\d{1,2},?\s+\d{4}\b"
    r"|\b\d{1,2}[/.]\d{1,2}[/.]\d{4}\b"
)


#: How much of a date the source stated. `none`: a default date, not a real one (spec
#: 2026-11-15 §2); `half` is H1/H2 (plan question 19).
PRECISIONS = ("day", "month", "quarter", "half", "year", "none")
_COARSENESS = {p: i for i, p in enumerate(PRECISIONS)}
TIME_OF_DAY_MAX = 40
#: An end on or after this is open (SCD2's open-end sentinel, and `date.max`).
OPEN_END = "9999-12-31"

_RANGE_RE = re.compile(
    r"^(?:from\s+)?(?P<a>.+?)\s*(?:\bto\b|\buntil\b|\s[-–—]\s|–|—)\s*(?P<b>.+)$", re.IGNORECASE
)
#: `2026-01-27/28`: a range whose end gives only the day.
_SLASH_DAY_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})/(\d{1,2})$")
_DAY_ONLY_RE = re.compile(r"^\d{1,2}$")
#: An ISO datetime's `T`, read as a space so the time is split off like any other.
_ISO_T_RE = re.compile(r"(\d{4}-\d{2}-\d{2})T(?=\d)")
#: A time, with an optional zone: a known abbreviation or a numeric offset. An open
#: `[A-Z]{2,5}` would eat "TO" or "AT".
_TIME_RE = re.compile(
    r"\b(\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?"
    r"(?:Z\b|[+-]\d{2}:?\d{2}\b|\s*(?:UTC|GMT|Z|BST|CET|CEST|IST|[ECMP][SD]T)\b)?)"
)
_QUALIFIER_RE = re.compile(r"\(([^()]*)\)\s*$")
_QUARTER_RE = re.compile(r"^(?:(\d{4})-?Q([1-4])|Q([1-4])\s+(\d{4}))$", re.IGNORECASE)
_HALF_RE = re.compile(r"^(?:H([12])\s+(\d{4})|(\d{4})-?H([12]))$", re.IGNORECASE)
_MONTH_YEAR_RE = re.compile(r"^([A-Za-z]+)\.?\s+(\d{4})$")
#: A year in a residual text: such a tail is another date, not a time of day.
_YEAR_IN_TEXT = re.compile(r"\b\d{4}\b")


@dataclass(frozen=True)
class ValidTime:
    """A parsed valid-time value: `start`/`end` ISO dates (`end` exclusive), how much of the
    date was stated (`PRECISIONS`), and the time or qualifier text the source gave (kept,
    never compared)."""

    start: str
    end: str | None
    precision: str
    time_of_day: str | None

    @property
    def implied_end(self) -> str | None:
        """The exclusive end the precision implies: the next day, month, quarter, half or
        year; None when that is open (at or past `OPEN_END`)."""
        y, m, d = (int(x) for x in self.start.split("-"))
        try:
            if self.precision == "day":
                end = (date(y, m, d) + timedelta(days=1)).isoformat()
            else:
                months = {"month": 1, "quarter": 3, "half": 6, "year": 12}.get(self.precision)
                if not months:
                    return self.start
                total = (y * 12 + m - 1) + months
                end = date(total // 12, total % 12 + 1, 1).isoformat()
        except (OverflowError, ValueError):
            return None
        return None if end >= OPEN_END else end


def _checked(year: int, month: int, day: int) -> str | None:
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def _parse_day(v: str) -> str | None:
    """A whole value that is one day-precision date, as ISO-8601, else None.

    Accepts ISO, '15 March 2026', '15th Mar 2026', 'March 15, 2026' and numeric
    '15/03/2026' or '15.03.2026' (day first; '03/15/2026', which can only be month
    first, is read so). An impossible date ('2026-02-30') is None.
    """
    m = _NUMERIC_RE.match(v)
    if m:
        first, second, year = (int(g) for g in m.groups())
        day, month = (second, first) if first <= 12 < second else (first, second)
        return _checked(year, month, day)
    m = _ISO_FULL_RE.fullmatch(v)
    if m:
        return _checked(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = _DMY_RE.match(v)
    if m and m.group(2).lower() in _MONTHS:
        return _checked(int(m.group(3)), _MONTHS[m.group(2).lower()], int(m.group(1)))
    m = _MDY_RE.match(v)
    if m and m.group(1).lower() in _MONTHS:
        return _checked(int(m.group(3)), _MONTHS[m.group(1).lower()], int(m.group(2)))
    return None


def _one_date(text: str) -> tuple[str, str] | None:
    """(start, precision) of a single full or partial date, or None. Year 0 is no date."""
    v = text.strip().rstrip(".,;")
    found = None
    m = _QUARTER_RE.match(v)
    if m:
        year = int(m.group(1) or m.group(4))
        quarter = int(m.group(2) or m.group(3))
        found = f"{year:04d}-{3 * (quarter - 1) + 1:02d}-01", "quarter"
    elif m := _HALF_RE.match(v):
        year, half = (m.group(2), m.group(1)) if m.group(1) else (m.group(3), m.group(4))
        found = f"{int(year):04d}-{1 if half == '1' else 7:02d}-01", "half"
    elif (m := _MONTH_YEAR_RE.match(v)) and m.group(1).lower() in _MONTHS:
        found = f"{int(m.group(2)):04d}-{_MONTHS[m.group(1).lower()]:02d}-01", "month"
    elif m := _ISO_PARTIAL_RE.match(v):
        if not m.group(2):
            found = f"{m.group(1)}-01-01", "year"
        elif 1 <= int(m.group(2)) <= 12:
            found = f"{m.group(1)}-{m.group(2)}-01", "month"
    else:
        iso = _parse_day(v)
        found = (iso, "day") if iso else None
    if found and found[0].startswith("0000"):
        return None
    return found


def _day_in_month_of(start: str, day: str) -> tuple[str, str] | None:
    """`28` after `2026-01-27`: the same month's day, or None when it is no date."""
    iso = _checked(int(start[:4]), int(start[5:7]), int(day))
    return (iso, "day") if iso else None


def _dates_of(text: str) -> list[tuple[str, str]] | None:
    """The one date, or the two ends of a range, that `text` is in full; else None."""
    slash = _SLASH_DAY_RE.match(text)
    if slash:
        first = _one_date(slash.group(1))
        second = _day_in_month_of(slash.group(1), slash.group(2)) if first else None
        return [first, second] if first and second else None
    r = _RANGE_RE.match(text)
    if r:
        a = _one_date(r.group("a"))
        b_text = r.group("b").strip().rstrip(".,;")
        if a and a[1] == "day" and _DAY_ONLY_RE.match(b_text):
            b = _day_in_month_of(a[0], b_text)
        else:
            b = _one_date(b_text)
        if a and b:
            return [a, b]
    single = _one_date(text)
    return [single] if single else None


def _is_date_value(value: str) -> bool:
    """Whether `value` is a date or a range on its own ("2026-03", "Q1 2026 to Q2 2026"),
    allowing only a trailing parenthesised qualifier ("2026 (draft)"). Prose after a
    number ("2024 budget", "1500 units") is not one."""
    text = " ".join(_QUALIFIER_RE.sub("", value).split())
    return bool(text) and _dates_of(text) is not None


def parse_valid(value) -> ValidTime | None:
    """Parse one valid-time value (spec 2026-11-15 §3.1). Pure, never raises; None when it
    holds no date.

    A range (`A to B`, `A - B`, `A – B`, `A/B` with a day-only `B`, `from A until B`) gives
    `end = B`'s implied end, exclusive, and the coarser end's precision; an end not after
    the start, or at `OPEN_END` or later, is dropped (open). Partial dates (`YYYY`,
    `YYYY-MM`, `YYYY-Qn`, `Qn YYYY`, `Month YYYY`, `H1/H2 YYYY`) start on their first day.
    Times (`HH:MM`, optional zone) are taken out before the dates are read, the first kept
    as `time_of_day`, as is a trailing parenthesised qualifier. A day or month followed by
    prose with no other date ("2026-01-07 evening") keeps the prose, in its order, as
    `time_of_day`; a year followed by prose ("1500 units") is no date. `time_of_day` is
    capped at `TIME_OF_DAY_MAX` characters and never moves the date.
    """
    if value is None:
        return None
    text = " ".join(str(value).split())
    if not text:
        return None
    text = _ISO_T_RE.sub(r"\1 ", text)
    qualifier = None
    q = _QUALIFIER_RE.search(text)
    if q:
        qualifier = q.group(1).strip() or None
        text = text[: q.start()].strip()
    with_times = text
    times = [t.group(1).strip() for t in _TIME_RE.finditer(text)]
    text = " ".join(_TIME_RE.sub(" ", text).split())

    notes = [times[0]] if times else []
    parts = _dates_of(text) if text else None
    if parts is None:
        head, _, tail = text.partition(" ")
        single = _one_date(head)
        if single is None or single[1] not in ("day", "month") or _YEAR_IN_TEXT.search(tail):
            return None
        # The residual prose in its original order, times included ("at 10:30").
        rest = with_times.partition(" ")[2] if with_times.startswith(head + " ") else tail
        notes = [rest.strip()] if rest.strip() else []
        parts = [single]
    if qualifier:
        notes.append(qualifier)

    start, precision = parts[0]
    end = None
    if len(parts) == 2:
        end = ValidTime(parts[1][0], None, parts[1][1], None).implied_end
        if end and end > start:
            precision = max((parts[0][1], parts[1][1]), key=_COARSENESS.__getitem__)
        else:
            end = None
    time_of_day = " ".join(notes)[:TIME_OF_DAY_MAX] or None
    return ValidTime(start, end, precision, time_of_day)


def parse_iso(value: str | None) -> str | None:
    """The start of `parse_valid(value)` as an ISO date, for readers that need only a date.

    A partial date is its first day (`2026` -> `2026-01-01`); a range is its start.
    """
    parsed = parse_valid(value)
    return parsed.start if parsed else None


def find_date(text: str | None) -> str | None:
    """The earliest date `parse_iso` can read anywhere in `text`, as ISO-8601."""
    for match in _DATE_IN_TEXT.finditer(text or ""):
        iso = parse_iso(match.group(0))
        if iso:
            return iso
    return None


def widen_as_of(value: str) -> str:
    """A year or month `--asOf` as its last day, so `'2026-05-01' <= asOf` holds for 2026.

    A day, or a day with a time, is returned unchanged. Valid-time strings compare as text,
    and `'2026-05-01' <= '2026'` is false -- the defect this fixes (spec 2026-11-15 §1.5).
    """
    if re.fullmatch(r"\d{4}", value):
        return f"{value}-12-31"
    m = re.fullmatch(r"(\d{4})-(\d{2})", value)
    if m:
        year, month = int(m.group(1)), int(m.group(2))
        if not 1 <= month <= 12:
            raise ValueError(
                f"--asOf must be an ISO date (YYYY[-MM[-DD]]) or 'today'/'now'; got {value!r}"
            )
        return f"{value}-{calendar.monthrange(year, month)[1]:02d}"
    return value


def _find_header_date(md_text: str, labels: list[str]) -> str | None:
    """`_find_header_date_text`'s date as ISO-8601 (a partial date's first day)."""
    return parse_iso(_find_header_date_text(md_text, labels))


def _find_header_date_text(md_text: str, labels: list[str]) -> str | None:
    """The text of a document date from its header, readable by `parse_valid`.

    For each label in order, every line that gives it -- a table row
    "| Label | value |", "Label: value", the label and its value on one line
    ("Dated 01/01/2026"), or a defined term ("'Amendment Date' means 1 August 2025")
    -- and the first value that holds a readable date: a value that is a date or a
    range on its own ("2026-03", "Q1 2026 to Q2 2026", "2026 (draft)"), kept as text
    so `parse_valid` keeps its precision and end; else the first day `find_date`
    finds inside it. A label whose values hold none (a signature block's empty
    "Date:", "2024 budget") does not answer; the next label, then the schema's
    patterns and default, are tried instead."""
    for label in labels:
        escaped = re.escape(label)
        for pattern in (
            r"^\|[ \t]*" + escaped + r"[ \t]*\|[ \t]*([^|\n]+?)[ \t]*\|",
            r"^[ \t]*\**[ \t]*" + escaped + r"[ \t]*:\**[ \t]*(.+?)[ \t]*$",
            r"^[ \t]*\**[ \t]*" + escaped + r"\**[ \t]+(.+?)[ \t]*$",
            # a defined term: "- 'Amendment Date' means 1 August 2025."
            r"^[^\n]*?['\"\u2018\u201c]" + escaped + r"['\"\u2019\u201d][ \t]+means[ \t]+(.+?)[ \t]*$",
        ):
            for m in re.finditer(pattern, md_text, re.IGNORECASE | re.MULTILINE):
                value = m.group(1).strip().strip("*")
                if _is_date_value(value):
                    return value
                iso = find_date(value)
                if iso:
                    return iso
    return None


def _find_header_value(md_text: str, labels: list[str]) -> str | None:
    """Find a label's value in the markdown body.

    Tries two formats, in order, since the real corpus uses the table form
    exclusively (verified against banking_document_corpus/policies/*.md —
    every document uses a "| Field | Value |" metadata table, never colon
    prose):
      1. Markdown table row: "| Label | Value |"
      2. Colon-delimited prose: "**Label:** value" / "Label: value"
    """
    for label in labels:
        table_pat = re.compile(
            r"^\|\s*" + re.escape(label) + r"\s*\|\s*([^|]+?)\s*\|",
            re.IGNORECASE | re.MULTILINE,
        )
        m = table_pat.search(md_text)
        if m:
            return m.group(1).strip().strip("*").strip()
        prose_pat = re.compile(
            r"^\**[ \t]*" + re.escape(label) + r"[ \t]*:\**[ \t]*(.+?)[ \t]*$",
            re.IGNORECASE | re.MULTILINE,
        )
        m = prose_pat.search(md_text)
        if m:
            return m.group(1).strip().strip("*").strip()
    return None


#: The places a `temporal.document_patterns` entry can look, each mapped to
#: the text it reads. The source name doubles as the recorded `time_source`.
_PATTERN_SOURCES = ("filename", "first_line")


def _match_document_pattern(
    patterns: list, md_text: str, filename: str | None
) -> tuple[str, str] | None:
    """The first `document_patterns` entry whose regex finds a date: (matched text, source),
    the text readable by `parse_valid` (so its precision survives).

    Each entry is a one-key map, `{filename: <regex>}` (matched against the
    filename without its extension) or `{first_line: <regex>}` (the body's
    first non-blank line, stripped). The regex's first group is the date, or
    the whole match when it has no group. A match that `parse_iso` can't read
    is skipped rather than stored raw -- a pattern is a guess about where a
    date might be, unlike a label, which says "the date is here".
    """
    first_line = next((ln.strip() for ln in md_text.splitlines() if ln.strip()), "")
    subjects = {"filename": Path(filename).stem if filename else "", "first_line": first_line}
    for entry in patterns or []:
        if not isinstance(entry, dict) or len(entry) != 1:
            logger.warning("temporal.document_patterns: ignoring malformed entry {!r}", entry)
            continue
        ((source, regex),) = entry.items()
        if source not in _PATTERN_SOURCES:
            logger.warning(
                "temporal.document_patterns: unknown source {!r} (expected one of {})",
                source, ", ".join(_PATTERN_SOURCES),
            )
            continue
        m = re.search(str(regex), subjects[source])
        if not m:
            continue
        text = m.group(1) if m.groups() else m.group(0)
        if parse_valid(text):
            return text, source
    return None


def lift_document_dates(
    md_text: str,
    frontmatter: dict,
    mapping: dict,
    defaults: dict | None = None,
    *,
    patterns: dict | None = None,
    filename: str | None = None,
) -> dict:
    """Return canonical document props from header labels / frontmatter / patterns.

    mapping example: {"valid_from": ["Effective Date"], "revised": ["Last Updated"],
                      "version": ["Version"]}
    patterns example: {"valid_from": [{"filename": r"^(\\d{4}-\\d{2}-\\d{2})$"}]}
    Labels are tried first; `patterns` (the schema's `temporal.document_patterns`)
    only when no label answers -- see `_match_document_pattern`.
    Records time_source: 'header' | 'frontmatter' | 'filename' | 'first_line', and
    `valid_precision`, how much of `valid_from` was stated (`parse_valid`; `none` for the
    `ingestion_date` default). A ranged `valid_from` sets `valid_to` (exclusive) when no
    `valid_to` was found. A `revised` date ("Last Updated") is kept as `revised` and never
    becomes `valid_from`: a revision date is not when the document took effect, so a
    document with only a revision date takes the default date (spec 2026-11-15 §4).
    """
    out: dict = {}
    source = None
    range_end = None
    patterns = patterns or {}
    for canon in [*mapping, *(k for k in patterns if k not in mapping)]:
        labels = mapping.get(canon) or []
        # A date is taken only where the header holds one; a version is any value.
        raw = (_find_header_value(md_text, labels) if canon == "version"
               else _find_header_date_text(md_text, labels))
        found_in = "header" if raw is not None else None
        if raw is None:
            for lbl in labels:
                if frontmatter.get(lbl.lower().replace(" ", "_")) or frontmatter.get(lbl):
                    raw = str(frontmatter.get(lbl.lower().replace(" ", "_")) or frontmatter.get(lbl))
                    found_in = "frontmatter"
                    break
        if raw is None and canon == "valid_from" and frontmatter.get("date"):
            raw = str(frontmatter["date"])
            found_in = "frontmatter"
        if raw is None and patterns.get(canon):
            matched = _match_document_pattern(patterns[canon], md_text, filename)
            if matched:
                raw, found_in = matched
        if found_in and canon != "revised":  # time_source says where the dating came from
            source = source or found_in
        if raw is None:
            continue
        if canon == "version":
            # Strip trailing annotations like "1.0 (Updated Monthly)" down to the bare
            # numeric token — supersession notices cite a bare version ("Version 1.0")
            # and resolution matches by exact string equality, so an annotated value
            # would never match. Non-numeric version schemes are kept as-is.
            m = re.match(r"\s*(\d+(?:\.\d+)*)", raw)
            out["version"] = m.group(1) if m else raw.strip()
        else:
            parsed = parse_valid(raw)
            if parsed:
                out[canon] = parsed.start
                if canon == "valid_from":
                    out["valid_precision"] = parsed.precision
                    range_end = parsed.end
            else:
                # Never store text as a date: it sorts wrongly against ISO dates (spec 1.5).
                out.setdefault("unparsed", []).append(canon)
    if range_end and "valid_to" not in out:
        # A ranged date ("2026-01 to 2026-03") ends the document's validity when no
        # `valid_to` label says otherwise, as a fact's range does (spec 2026-11-15 §3.2).
        out["valid_to"] = range_end
    # Without a stated `valid_from` the default dates the document, whatever else was found
    # (a version, a revision date, an end); those are kept beside it.
    if "valid_from" in out:
        out["time_source"] = source or "header"
    elif defaults and defaults.get("valid_from") == "ingestion_date":
        out["valid_from"] = date.today().isoformat()      # document time is local
        out["valid_precision"] = "none"                    # a default date is not a date (spec §2)
        out["time_source"] = defaults.get("time_source", "default_ingestion")
        out["valid_from_inferred"] = defaults.get("valid_from_inferred", True)
    elif "valid_to" in out or "version" in out:
        out["time_source"] = source or "header"
    return out


def _deep_merge_temporal(parent: dict, child: dict) -> dict:
    """Merge a parent domain's `temporal:` block under a child's.

    Semantics (parent is the shared/default layer, child is the specific override):
      - defaults: parent as base, child overrides individual keys.
      - relative_anchor: child scalar wins if present, else parent's.
      - document: per-canonical-key union of label lists, parent-first, deduped.
      - document_patterns: per-canonical-key, the child's list replaces the
        parent's -- patterns are tried in order, so a union would leave the
        parent's guesses ahead of the child's.

    `entities` is deliberately absent here (Phase 1): per-class temporal mapping
    now lives on each class's own `properties` declarations (a property tagged
    `temporal: valid_from`), inherited the same way the rest of `entity_types`
    is -- via `domains harmonize`'s dict merge, not this runtime merge. See
    `_entity_temporal_mapping`.
    """
    merged: dict = {}

    defaults = {**(parent.get("defaults") or {}), **(child.get("defaults") or {})}
    if defaults:
        merged["defaults"] = defaults

    anchor = child.get("relative_anchor") or parent.get("relative_anchor")
    if anchor:
        merged["relative_anchor"] = anchor

    parent_doc = parent.get("document") or {}
    child_doc = child.get("document") or {}
    document: dict = {}
    for key in {*parent_doc, *child_doc}:
        p_vals = parent_doc.get(key, [])
        p_vals = p_vals if isinstance(p_vals, list) else [p_vals]
        c_vals = child_doc.get(key, [])
        c_vals = c_vals if isinstance(c_vals, list) else [c_vals]
        seen: list = []
        for v in [*p_vals, *c_vals]:
            if v not in seen:
                seen.append(v)
        document[key] = seen
    if document:
        merged["document"] = document

    patterns = {**(parent.get("document_patterns") or {}), **(child.get("document_patterns") or {})}
    if patterns:
        merged["document_patterns"] = patterns

    return merged


def load_schema(domain: str, schemas_dir: Path | None = None) -> dict:
    """Load a domain's schema, deep-merging inherited `temporal:` from a dotted parent.

    For a leaf domain like `banking.policy`, also loads `banking_schema.yaml` and
    merges its `temporal:` block underneath the child's (see `_deep_merge_temporal`)
    and its `property_aliases:` map (child entries win).
    Other keys (prompts, entity_types, etc.) are NOT inherited here — that
    composition happens at build time via `artmind domains harmonize`.

    `schemas_dir` defaults to `DOMAIN_SCHEMAS_DIR`. `vault sync` passes a scratch
    copy of the schemas committed at HEAD, never the working tree (spec
    2026-09-26 §14 A1).
    """
    schemas_dir = Path(schemas_dir) if schemas_dir is not None else DOMAIN_SCHEMAS_DIR
    path = schemas_dir / f"{domain}_schema.yaml"
    from artmind import schema_yaml
    if not path.exists():
        return {}
    schema = schema_yaml.load(path) or {}
    if "." in domain:
        parent_name = domain.rsplit(".", 1)[0]
        parent_path = schemas_dir / f"{parent_name}_schema.yaml"
        if parent_path.exists():
            parent_schema = schema_yaml.load(parent_path) or {}
            schema["temporal"] = _deep_merge_temporal(
                parent_schema.get("temporal") or {}, schema.get("temporal") or {}
            )
            # A domain family names its properties one way: the parent's
            # aliases apply under the child, the child's own entries winning.
            aliases = {**(parent_schema.get("property_aliases") or {}), **(schema.get("property_aliases") or {})}
            if aliases:
                schema["property_aliases"] = aliases
    return schema


def canonical_entity_dates(entity: dict, schema_entities: dict, anchor: str | None) -> dict:
    """Map an entity's schema-declared date property to canonical props.

    schema_entities: {ENTITY_CLASS: {canonical_key: domain_property_name, ...}}
    Returns {} when the class has no temporal mapping or the value is absent.
    Deterministic parse only; unparseable values are left for the LLM leftover pass.
    """
    cls = entity.get("entity_class", "")
    mapping = schema_entities.get(cls)
    if not mapping:
        return {}
    props = entity.get("properties", entity)
    out: dict = {}
    unresolved: dict = {}
    for canon, domain_prop in mapping.items():
        raw = props.get(domain_prop)
        if raw is None:
            continue
        iso = parse_iso(str(raw))
        if iso:
            out[canon] = iso
        else:
            unresolved[canon] = str(raw)
    if out:
        out["time_source"] = "property"
    if unresolved:
        out["_unresolved"] = unresolved
        out["_anchor"] = anchor
    return out


def _entity_temporal_mapping(schema: dict) -> dict:
    """Build {ENTITY_CLASS: {canonical_key: domain_property_name}} from each
    class's `properties` declarations.

    Post-redesign home for what used to live at `temporal.entities` (folded
    into the property declarations per Phase 1 -- e.g. `effective_date:
    {temporal: valid_from}` on PRODUCT). Same output shape as before, so
    `canonical_entity_dates` (the consumer) is unchanged.
    """
    mapping: dict = {}
    for cls, decl in (schema.get("entity_types") or {}).items():
        class_map = {}
        for prop, prop_decl in (decl.get("properties") or {}).items():
            canon = prop_decl.get("temporal") if isinstance(prop_decl, dict) else None
            if canon:
                class_map[canon] = prop
        if class_map:
            mapping[cls] = class_map
    return mapping


def date_is_only_the_default(schema: dict, document_dates: dict) -> bool:
    """Whether the document's date is just the schema's default (the ingestion date), not a date
    the document itself carries: it anchors nothing and must not be presented as the document's."""
    default_source = ((schema.get("temporal") or {}).get("defaults") or {}).get("time_source", "default_ingestion")
    return document_dates.get("_valid_time_source") == default_source


def relative_anchor_date(schema: dict, document_dates: dict) -> str | None:
    """The date this document's relative phrases resolve against, or None.

    `temporal.relative_anchor` names a document-level date, e.g.
    `document.valid_from`; `document_dates` is `_document_valid_time`'s
    output (`_valid_from`, `_valid_time_source`, ...). None when the schema
    sets no anchor or names anything else, and when the document's date is
    only the schema's default: an ingestion date anchors nothing -- "today"
    in a journal entry is the entry's day, not the day it was ingested.
    """
    t = schema.get("temporal") or {}
    anchor = t.get("relative_anchor")
    if not isinstance(anchor, str) or not anchor.startswith("document."):
        return None
    if date_is_only_the_default(schema, document_dates):
        return None
    value = document_dates.get("_" + anchor.split(".", 1)[1])
    return parse_iso(str(value)) if value else None


def _temporal_mapping(schema: dict) -> tuple[dict, dict, str | None]:
    """Return (document_mapping, entities_mapping, relative_anchor) from a schema."""
    t = schema.get("temporal") or {}
    return t.get("document", {}), _entity_temporal_mapping(schema), t.get("relative_anchor")








_SUPERSEDES_VER_RE = re.compile(
    r"supersedes?.*?Version\s+([0-9.]+)(\s*\([^)]*\))?", re.IGNORECASE
)
_EFFECTIVE_RE = re.compile(
    r"effective(?:\s+Date)?[:\s]+([0-9]{4}-[0-9]{2}-[0-9]{2}|\d{1,2}\s+[A-Za-z]+\s+\d{4})",
    re.IGNORECASE,
)
_NOTICE_SECTION_RE = re.compile(r"##\s*Supersession Notice\s*\n(.*?)(?=\n##|\n---|\Z)", re.IGNORECASE | re.DOTALL)
_TRAILING_NUMERIC_SUFFIX_RE = re.compile(r"_v?\d+$", re.IGNORECASE)
_WIKILINK_TARGET_RE = re.compile(r"\[\[([^\]|#]+)")


def _title_stem(name: str) -> str:
    """Normalize a document name to its title family for collision/candidate matching.

    Strips the extension and any trailing numeric or "_v<N>" suffixes (repeatedly) so
    that dated/versioned siblings of the same document family compare equal — e.g.
    interest_rate_schedule_2026, _2026_02, _2026_03 and policy_complaints, _v2, _v3
    all reduce to their shared family stem. Names with non-numeric suffixes (e.g. two
    distinct case-file exhibits that both happen to be version "1.0") are left distinct.
    """
    stem = Path(name).stem
    while True:
        m = _TRAILING_NUMERIC_SUFFIX_RE.search(stem)
        if not m:
            return stem
        stem = stem[:m.start()]


def parse_supersession_metadata_table(md_text: str) -> dict | None:
    """Parse an explicit metadata-table 'Supersedes' row as an alternate notice format.

    Some documents self-declare lineage via a `| Supersedes | [[doc_name]] |`
    metadata-table row (naming the superseded document directly) plus an
    `| Effective Date | ... |` row, instead of a prose "## Supersession Notice"
    section referencing a version number (see parse_supersession_notice). Returns
    the older document's name (not a version) so callers must resolve it by name.
    """
    raw = _find_header_value(md_text, ["Supersedes"])
    if not raw or raw.strip().lower() == "none":
        return None
    link = _WIKILINK_TARGET_RE.search(raw)
    doc_name = (link.group(1) if link else raw).strip()
    if not doc_name:
        return None
    effective = parse_iso(_find_header_value(md_text, ["Effective Date"]))
    return {"superseded_doc_name": doc_name, "effective": effective}


def parse_supersession_notice(md_text: str) -> dict | None:
    """Parse an explicit 'Supersession Notice' section for the superseded version + effective date.

    Strictly scoped to the "## Supersession Notice" section — if no such section
    exists, returns None immediately rather than falling back to scanning the
    whole document body. A whole-body fallback would let this prose-oriented
    regex match a metadata-table "| Supersedes | Version X, [[doc]] |" row
    instead (that shape belongs exclusively to parse_supersession_metadata_table,
    which handles it correctly, including the separate "| Effective Date | ... |"
    row that this function's colon/whitespace-based effective-date regex cannot
    parse out of a table cell). The superseded version's OWN date is typically
    given in a parenthetical immediately following its "Version X" mention (e.g.
    "Version 2.0 (Effective Date: 2026-01-15)") — that span is excluded before
    searching for the effective date, so the search isn't fooled by which one
    merely comes first in reading order (the new document's effective date can
    appear before OR after the "supersedes" clause depending on phrasing).
    """
    section_match = _NOTICE_SECTION_RE.search(md_text)
    if not section_match:
        return None
    scope = section_match.group(1)
    m = _SUPERSEDES_VER_RE.search(scope)
    if not m:
        return None
    if m.group(2):
        excl_start, excl_end = m.span(2)
    else:
        excl_start = excl_end = m.end(1)
    search_scope = scope[:excl_start] + scope[excl_end:]
    eff = None
    em = _EFFECTIVE_RE.search(search_scope)
    if em:
        eff = parse_iso(em.group(1))
    return {"superseded_version": m.group(1).strip(), "effective": eff}






def supersession_effect(newer_doc_id: str, older_doc_id: str, scope: str = "document",
                        effective: str | None = None) -> dict:
    """The `effect` block of `apply_supersession`, from reads alone.

    Whether the edge exists already (the apply is idempotent), and, for
    `scope == "document"`, what retiring the older document moves
    (`lifecycle.plan_transition`). Call it before the apply: afterwards the
    older document's observations are already in history.
    """
    from artmind import supersession_records
    from artmind.cli_conventions import Change, Effect
    from artmind.effects import topics_touching
    from artmind.graph_query import read_session
    from artmind.lifecycle import plan_transition
    from artmind.observations import key_string

    rid = supersession_records.record_id(newer_doc_id, older_doc_id, scope)
    with read_session() as session:
        existing = session.run(
            "MATCH ()-[s:SUPERSEDES {record_id: $id}]->() RETURN count(s) AS n", id=rid,
        ).single()
        names = {
            r["id"]: r["name"] for r in session.run(
                "MATCH (d) WHERE (d:Document OR d:DocumentHistory) AND d.id IN $ids "
                "RETURN d.id AS id, d.name AS name", ids=[newer_doc_id, older_doc_id],
            ).data()
        }
        if effective is None:
            # The date the record will carry (read-only: the file and the newer document).
            effective = supersession_records.record_for(
                session, newer_doc_id, older_doc_id, scope, None, "manual")["effective"]
        # Ends of validity (spec 2026-11-15 §7.2): with no effective date nothing is closed.
        closing = (supersession_records.count_validity(session, older_doc_id, effective=effective)
                   if scope == "document" and effective else 0)
    already = bool(existing and existing.get("n"))
    changes = [Change("document_supersede", 0 if already else 1, [{
        "newer": names.get(newer_doc_id, newer_doc_id), "older": names.get(older_doc_id, older_doc_id),
        "scope": scope, "effective": effective,
    }])]
    records = [vault_ref(RELATIVE.curation_record(supersession_records.NAME, rid))]
    keys: list = []
    observations = 0
    if scope == "document":
        plan = plan_transition(older_doc_id, to_history=True)
        keys, observations = plan["keys"], plan["observations"]
        changes += [
            Change("observation_move", observations, []),
            Change("entity_change", len(keys), [{"key": key_string(tuple(k))} for k in keys]),
        ]
        if observations or keys:
            from artmind import lifecycle_records

            records.append(vault_ref(RELATIVE.curation_record(lifecycle_records.NAME, lifecycle_records.record_id(older_doc_id))))
        changes.append(Change("validity_closed", closing, [{"doc_id": older_doc_id, "valid_to": effective}]
                              if closing else []))
    older = names.get(older_doc_id, older_doc_id)
    return Effect(
        summary=(
            f"{'Re-assert' if already else 'Assert'} that {names.get(newer_doc_id, newer_doc_id)!r} supersedes "
            f"{older!r}" + (f": {observations} observation(s) move to history; {len(keys)} aggregate key(s) are rebuilt"
                            + (f"; {closing} node(s) without an end are valid to {effective}." if closing else
                               "; no end of validity is written (no effective date)." if not effective else ".")
                            if scope == "document" else ".")
        ),
        changes=changes,
        stale_topics=topics_touching(
            entity_keys=[key_string(tuple(k)) for k in keys], doc_ids=[newer_doc_id, older_doc_id],
            doc_names=[n for n in names.values() if n]),
        # `docs restore` brings the older document back; the SUPERSEDES edge is not un-asserted by any command.
        reversible=False, travels=True, records=records,
    ).to_json()


def apply_supersession(
    newer_doc_id: str,
    older_doc_id: str,
    scope: str = "document",
    effective: str | None = None,
    detected_by: str = "manual",
) -> dict:
    """Create (:Document)-[:SUPERSEDES]->(:Document) and retire the older side.

    Document-level lineage only. What it does NOT do any more is reach into the
    entity layer: `_retire_orphaned_entities` stamped `valid_to`,
    `superseded_by` and `status='superseded'` onto entities it guessed were
    solely sourced by the older document, using a `size(docIds) = 1` heuristic
    that failed silently — on the live corpus it fired on 2 of 5 supersessions
    and left 235 entities live.

    All three of those properties are projection-owned now and would be wiped
    by the next rebuild anyway. Instead, superseding a document **retires** it
    (`artmind.lifecycle`): its observations move to `history`, and any
    aggregate key left with zero `latest` observations loses its `:Entity`.
    Not a heuristic — an arithmetic fact about what is still asserted.

    The assertion travels (spec 2026-09-26 §15 A10): it is written to its
    record file, `.artmind/data/curation/supersessions/<id>.json`, and the
    graph is written from that record -- the same path `vault sync` applies
    on every other machine (`artmind.supersession_records`). The older
    document's `superseded_by` is recomputed from all of its `SUPERSEDES`
    edges, and (`scope: document`) it and its facts are closed at `effective`
    (spec 2026-11-15 §7.2; `supersession_records`: the document-level nodes where
    they have no end or a later one, observations where they have none); the returned `effective` is
    the record's, the date that close used.

    Idempotent.
    """
    from artmind import curation_records, supersession_records

    with neo4j_session() as session:
        record = supersession_records.record_for(
            session, newer_doc_id, older_doc_id, scope, effective, detected_by,
        )
        # The record file is written BEFORE the graph apply: if the apply
        # fails, the file stays and the next `vault sync` applies it (benign).
        fingerprint = curation_records.write_record(supersession_records.NAME, record)
        # One transaction: the edge, `superseded_by`, every end and the bump land together.
        # The keys it returns are rebuilt by the retirement below (scope document);
        # any other scope changes no observation.
        session.execute_write(supersession_records.apply, record, fingerprint)
    if scope == "document":
        # Retirement is document-granular by nature: a whole document's
        # assertions stop being the current record at once.
        from artmind.lifecycle import retire_document

        retire_document(older_doc_id, retired_by=f"supersede:{record['id']}")
    effective = record["effective"]
    logger.info("supersession: {} supersedes {} (scope={}, effective={})", newer_doc_id, older_doc_id, scope, effective)
    return {"newer": newer_doc_id, "older": older_doc_id, "scope": scope, "effective": effective}

def _unsupersede_state(newer_doc_id: str, older_doc_id: str, scope: str) -> dict:
    """Reads only: does the edge exist, how many other `SUPERSEDES` edges point
    at the older document, is it retired, and both names."""
    from artmind.graph_query import read_session

    with read_session() as session:
        edge = session.run(
            "MATCH (a)-[s:SUPERSEDES {scope: $scope}]->(b) WHERE a.id = $newer AND b.id = $older "
            "RETURN count(s) AS n", newer=newer_doc_id, older=older_doc_id, scope=scope,
        ).single()
        others = session.run(
            "MATCH (a)-[s:SUPERSEDES]->(b) WHERE b.id = $older AND NOT (a.id = $newer AND s.scope = $scope) "
            "RETURN count(s) AS n", newer=newer_doc_id, older=older_doc_id, scope=scope,
        ).single()
        docs = session.run(
            "MATCH (d) WHERE (d:Document OR d:DocumentHistory) AND d.id IN $ids "
            "RETURN d.id AS id, d.name AS name, d:DocumentHistory AS retired, d._domain AS domain",
            ids=[newer_doc_id, older_doc_id],
        ).data()
    by_id = {r["id"]: r for r in docs}
    return {
        "edge": bool(edge and edge.get("n")),
        "others": int((others or {}).get("n") or 0),
        "retired": bool((by_id.get(older_doc_id) or {}).get("retired")),
        "names": {i: (r.get("name") or i) for i, r in by_id.items()},
        "domains": sorted({r["domain"] for r in by_id.values() if isinstance(r.get("domain"), str)}),
    }


def unsupersede_effect(newer_doc_id: str, older_doc_id: str, scope: str = "document", state: dict | None = None) -> dict:
    """The `effect` block of `unapply_supersession`, from reads alone."""
    from artmind import supersession_records
    from artmind.cli_conventions import Change, Effect
    from artmind.effects import topics_touching
    from artmind.lifecycle import plan_transition
    from artmind.observations import key_string

    state = state or _unsupersede_state(newer_doc_id, older_doc_id, scope)
    names = state["names"]
    newer, older = names.get(newer_doc_id, newer_doc_id), names.get(older_doc_id, older_doc_id)
    rid = supersession_records.record_id(newer_doc_id, older_doc_id, scope)
    # An older document still retired with nothing superseding it is restored even when the edge is
    # already gone, so a rerun after a failed restore finishes the job.
    restores = state["retired"] and state["others"] == 0
    changes = [Change("document_unsupersede", 1 if state["edge"] else 0, [{"newer": newer, "older": older, "scope": scope}])]
    records = [vault_ref(RELATIVE.curation_record(supersession_records.NAME, rid))]
    keys: list = []
    observations = 0
    if restores:
        plan = plan_transition(older_doc_id, to_history=False)
        keys, observations = plan["keys"], plan["observations"]
        changes += [
            Change("document_restore", 1, [{"doc_id": older_doc_id, "name": older}]),
            Change("observation_move", observations, []),
            Change("entity_change", len(keys), [{"key": key_string(tuple(k))} for k in keys]),
        ]
        from artmind import lifecycle_records

        records.append(vault_ref(RELATIVE.curation_record(lifecycle_records.NAME, lifecycle_records.record_id(older_doc_id))))
    # The ends this record wrote are removed unless another supersession still closes them.
    reopening = 0
    if scope == "document" and state["edge"] and state["others"] == 0:
        from artmind.graph_query import read_session

        with read_session() as session:
            reopening = supersession_records.count_validity(session, older_doc_id, closed_by=rid)
    if scope == "document":
        changes.append(Change("validity_reopened", reopening, [{"doc_id": older_doc_id}] if reopening else []))
    domains = state.get("domains") or []
    if not state["edge"] and restores:
        summary = (f"No supersession of {older!r} by {newer!r} to remove; {older!r} is still retired and nothing "
                   f"supersedes it, so it is restored: {observations} observation(s) move to latest, "
                   f"{len(keys)} aggregate key(s) are rebuilt.")
    elif not state["edge"]:
        summary = f"No supersession of {older!r} by {newer!r} to remove."
    else:
        summary = f"Remove the assertion that {newer!r} supersedes {older!r}" + (
            f"; {older!r} is restored: {observations} observation(s) move to latest, {len(keys)} aggregate key(s) are rebuilt."
            if restores else
            ("; it stays retired because another supersession still points at it." if state["retired"] and state["others"] else "."))
    if reopening:
        summary += f" {reopening} node(s) this supersession ended are valid again."
    if len(domains) > 1 and restores:
        summary += (f" Warning: the documents span several domains ({', '.join(domains)}), so the embedding "
                    "sweep after the restore is skipped; run `artmind ingest embed-passages` afterwards.")
    return Effect(
        summary=summary,
        changes=changes,
        stale_topics=topics_touching(
            entity_keys=[key_string(tuple(k)) for k in keys], doc_ids=[newer_doc_id, older_doc_id],
            doc_names=[n for n in names.values() if n]),
        reversible=True,
        undo=("artmind ingest supersede" + (f" --domain {domains[0]}" if domains else "")
              + f" --newer {newer} --older {older}"),
        travels=True, records=records,
    ).to_json()


def unapply_supersession(newer_doc_id: str, older_doc_id: str, scope: str = "document") -> dict:
    """Reverse `apply_supersession`: delete the record file, delete the edge and
    recompute the older document's `superseded_by` and ends of validity
    (reopening what this supersession closed) in one transaction
    that also bumps the catalogue generation, then restore the older document
    when nothing else supersedes it. Idempotent."""
    from artmind import curation_records, supersession_records
    from artmind.catalogue import state as catalogue_state

    state = _unsupersede_state(newer_doc_id, older_doc_id, scope)
    restore = state["retired"] and state["others"] == 0
    if not state["edge"]:
        curation_records.delete_record(
            supersession_records.NAME, supersession_records.record_id(newer_doc_id, older_doc_id, scope))
        if restore:
            from artmind.lifecycle import restore_document

            domains = state.get("domains") or []
            restore_document(older_doc_id, domains[0] if len(domains) == 1 else None)
        return {"newer": newer_doc_id, "older": older_doc_id, "scope": scope, "removed": False, "restored": restore}

    def _tx(tx):
        record = supersession_records.record_for(tx, newer_doc_id, older_doc_id, scope, None, "manual")
        keys = supersession_records.remove(tx, record)
        if keys:
            # The reopened observations' `_valid_to` reaches their entities now, also when the
            # older document stays live (restored by `docs restore` before this unsupersede).
            from artmind import projection

            projection.rebuild(tx, keys, synthesis_loader=lambda ks: projection.load_synthesis_batch(tx, ks))
        catalogue_state.bump(tx, record["domains"])
        return record["domains"]

    with neo4j_session() as session:
        # The record file first, as `restore_document` does with lifecycle records:
        # if the graph write fails, `vault sync` removes the edge from the missing file.
        curation_records.delete_record(
            supersession_records.NAME, supersession_records.record_id(newer_doc_id, older_doc_id, scope))
        domains = session.execute_write(_tx)
    if restore:
        from artmind.lifecycle import restore_document

        restore_document(older_doc_id, domains[0] if len(domains) == 1 else None)
    logger.info("unsupersede: {} no longer supersedes {} (scope={}, restored={})", newer_doc_id, older_doc_id, scope, restore)
    return {"newer": newer_doc_id, "older": older_doc_id, "scope": scope, "removed": True, "restored": restore}





def _read_md_body(md_file: Path) -> str | None:
    if not md_file.exists():
        return None
    from artmind.ingest import _parse_md_frontmatter
    _, body = _parse_md_frontmatter(md_file.read_text(encoding="utf-8"))
    return body


def _read_doc_body(name: str) -> str | None:
    """Return the markdown body for a registered document, or None if absent.
    Looks the markdown up by the bare name stem (documents staged before
    document keys); `_read_doc_body_for` prefers the recorded path."""
    from artmind.ingest import _markdown_path
    return _read_md_body(_markdown_path(Path(name).stem))


def _read_doc_body_for(doc: dict) -> str | None:
    """The body of a `:Document` row: the file its recorded `path` names (the
    keyed markdown of a binary, the note itself), else the name-stem lookup."""
    recorded = doc.get("path")
    if recorded:
        from artmind.document_identity import resolve_canonical_path
        try:
            body = _read_md_body(resolve_canonical_path(str(recorded)))
        except (ValueError, OSError):
            body = None
        if body is not None:
            return body
    return _read_doc_body(doc["name"])


def _resolve_version_candidate(citing_doc: dict, version: str, by_version_group: dict) -> dict | None:
    """Resolve a "Supersedes ... Version X" reference to the Document that version names.

    A bare version string like "2.0" is not a reliable global key on its own — unrelated
    documents routinely share the same boilerplate version (see the collision warning in
    detect_supersession). When more than one document in the domain carries `version`,
    only pick the one that also shares the citing document's title family (_title_stem);
    an unresolved collision is skipped rather than guessed, since a silently wrong
    SUPERSEDES link is worse than a missed one.
    """
    candidates = [g for g in by_version_group.get(version, []) if g["id"] != citing_doc["id"]]
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    citing_stem = _title_stem(citing_doc["name"])
    stem_matches = [g for g in candidates if _title_stem(g["name"]) == citing_stem]
    if len(stem_matches) == 1:
        return stem_matches[0]
    logger.warning(
        "supersession: version {!r} ambiguous for {!r} ({}) — {} same-version candidates, "
        "none uniquely matching title family {!r}; skipping",
        version, citing_doc["name"], citing_doc["id"], len(candidates), citing_stem,
    )
    return None


def _infer_family_supersessions(
    docs: list[dict], only_doc_name: str | None
) -> list[tuple[dict, dict, str]]:
    """Infer supersession pairs among same-title-family documents by valid_from.

    Only documents carrying a canonical valid_from participate. Members of a
    family are sorted by valid_from and linked as a chain of consecutive pairs
    (each newer document supersedes its immediate predecessor). A tie on
    valid_from is skipped — ambiguity is never guessed. When only_doc_name is
    set, only pairs whose NEWER side is that document are returned (the
    commit-time per-document scope). Returns (newer, older, effective) tuples
    with effective = the newer document's valid_from.
    """
    families: dict[str, list[dict]] = {}
    for d in docs:
        if d.get("valid_from"):
            families.setdefault(_title_stem(d["name"]), []).append(d)
    pairs: list[tuple[dict, dict, str]] = []
    for group in families.values():
        if len(group) < 2:
            continue
        group.sort(key=lambda d: str(d["valid_from"]))
        for older, newer in zip(group, group[1:]):
            if str(older["valid_from"]) == str(newer["valid_from"]):
                continue
            if only_doc_name is not None and newer["name"] != only_doc_name:
                continue
            pairs.append((newer, older, str(newer["valid_from"])))
    return pairs


def detect_supersession(domain: str, dry_run: bool = False, only_doc_name: str | None = None) -> dict:
    """Scan each document's markdown for an explicit supersession notice and apply it.

    Recognizes three supersession signals:
      1. A prose "## Supersession Notice" section naming a superseded Version
         number (parse_supersession_notice) — resolved against another Document
         in the same domain via lifted `version`.
      2. A metadata-table `| Supersedes | [[doc_name]] |` row naming the older
         document directly (parse_supersession_metadata_table) — resolved by
         document name instead of version, since these documents don't carry
         distinguishing version numbers (many independently use "1.0").
      3. When the domain schema sets temporal.defaults.supersede_on_title_family,
         a version chain is inferred among same-title-family documents ordered by
         canonical valid_from (see _infer_family_supersessions). Off by default:
         dated series (meeting notes, monthly reports) share a title family
         without superseding each other — only the schema author knows which
         semantics a domain has. Explicit notices take precedence per pair.

    Additive; safe to re-run.

    When `only_doc_name` is set, the version/name maps are still built from ALL
    documents in the domain (needed to resolve the older side of the notice),
    but the notice is only parsed and applied for the named document — this lets
    commit-time per-document callers reuse the same resolution logic without
    re-scanning or re-applying notices for every other document in the domain.
    """
    report: dict = {"domain": domain, "applied": [], "dry_run": dry_run}
    with neo4j_session() as session:
        docs = session.run(
            "MATCH (d:Document) WHERE d._domain=$domain "
            "RETURN d.id AS id, d.name AS name, d.version AS version, d._valid_from AS valid_from, d.path AS path",
            domain=domain,
        ).data()
    by_version_group: dict = {}
    for d in docs:
        if not d.get("version"):
            continue
        version = str(d["version"])
        by_version_group.setdefault(version, []).append(d)
    for version, group in by_version_group.items():
        if len(group) < 2:
            continue
        # A shared version string alone isn't a real collision — boilerplate values
        # like "1.0" are commonly reused across unrelated documents. Only warn when
        # the documents also look like the same title family (see _title_stem); a
        # cross-family collision (e.g. two unrelated policies both at "2.0") is
        # silent here and instead handled by _resolve_version_candidate below, which
        # skips rather than guesses when a citing document's notice is ambiguous.
        stems = {_title_stem(g["name"]) for g in group}
        if len(stems) > 1:
            continue
        for older, newer in zip(group, group[1:]):
            logger.warning(
                "supersession: version {!r} collision in domain {!r} between document {!r} ({}) and {!r} ({}); "
                "resolution requires a title-family match",
                version, domain, older["name"], older["id"], newer["name"], newer["id"],
            )
    by_stem_name = {Path(d["name"]).stem: d for d in docs}
    for d in docs:
        if only_doc_name is not None and d["name"] != only_doc_name:
            continue
        body = _read_doc_body_for(d)
        if body is None:
            continue
        older = None
        effective = None
        notice = parse_supersession_notice(body)
        if notice:
            candidate = _resolve_version_candidate(d, notice["superseded_version"], by_version_group)
            if candidate:
                older, effective = candidate, notice["effective"]
        if older is None:
            table_notice = parse_supersession_metadata_table(body)
            if table_notice:
                candidate = by_stem_name.get(table_notice["superseded_doc_name"])
                if candidate and candidate["id"] != d["id"]:
                    older, effective = candidate, table_notice["effective"]
        if older is None:
            continue
        from artmind import supersession_direction as sd

        side_d = {**d, "_valid_from": d.get("valid_from"), "meta": sd.meta_for(d)}
        side_o = {**older, "_valid_from": older.get("valid_from"), "meta": sd.meta_for(older)}
        decided = sd.decide(side_d, side_o)
        if (decided is not None and decided[0]["id"] != d["id"]) or sd.contradictory(side_d, side_o):
            report.setdefault("skipped", []).append(
                {"skipped": {"newer": d["id"], "older": older["id"]}, "reason": "direction contradicts metadata"}
            )
            continue
        # Guarantee an effective date whenever we can: without one,
        # apply_supersession never sets older._valid_to and the old version
        # stays "current" forever (the confirmed sop_account_opening bug). Fall
        # back to the newer document's own valid_from — the date the new
        # version itself takes effect is a reasonable, safe default. If the
        # newer document also lacks one, leave effective as None rather than
        # inventing a date from nothing.
        if not effective:
            effective = d.get("valid_from")
        report["applied"].append({"newer": d["id"], "older": older["id"], "effective": effective})
        if not dry_run:
            apply_supersession(d["id"], older["id"], "document", effective, detected_by="notice")

    # ── title-family inference (schema-gated third route) ─────────────────────
    # Explicit notices above take precedence: any pair they already applied this
    # run is skipped here. detected_by distinguishes the routes in the report and
    # on the SUPERSEDES edge; notice-derived report entries keep their original
    # shape (no detected_by key).
    defaults = (load_schema(domain).get("temporal") or {}).get("defaults") or {}
    if defaults.get("supersede_on_title_family"):
        applied_pairs = {(a["newer"], a["older"]) for a in report["applied"]}
        for newer, older, effective in _infer_family_supersessions(docs, only_doc_name):
            pair = (newer["id"], older["id"])
            if pair in applied_pairs:
                continue
            applied_pairs.add(pair)
            from artmind import supersession_direction as sd

            side_n = {**newer, "_valid_from": newer.get("valid_from"), "meta": sd.meta_for(newer)}
            side_o = {**older, "_valid_from": older.get("valid_from"), "meta": sd.meta_for(older)}
            decided = sd.decide(side_n, side_o)
            if (decided is not None and decided[0]["id"] != newer["id"]) or sd.contradictory(side_n, side_o):
                report.setdefault("skipped", []).append(
                    {"skipped": {"newer": newer["id"], "older": older["id"]},
                     "reason": "direction contradicts metadata"}
                )
                continue
            report["applied"].append(
                {"newer": newer["id"], "older": older["id"],
                 "effective": effective, "detected_by": "title_family"}
            )
            if not dry_run:
                apply_supersession(
                    newer["id"], older["id"], "document", effective,
                    detected_by="title_family",
                )
    return report
