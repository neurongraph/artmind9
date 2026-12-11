# P4a Linking Pipeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A schema that says `extraction: linking` is extracted by two calls per chunk — vocabulary linking (mentions, categories, occasions with role edges), then relationships over the validated ids — with every answer checked in code, each rejection logged, a derivation on every relationship and occasion, and occasion dates resolved by code first.

**Architecture:** A new package `artmind/linking/` holds pure, testable pieces: `candidates` (per-chunk candidate list from the domain vocabulary), `dates` (relative-date resolution), `prompts` (call 1 and call 2 text from the schema), `check` (validation of both answers, drop log). `ingest.extract_kg` uses them in place of the entities and relationships prompts when the schema opts in; the step names (`entities`, `relationships`), resume, the loss guard, properties, observations and commit stay as they are. The projection carries `role` and a merged `_derivation` onto `RELATES_TO`. The kg-extraction study's experiment module is deleted.

**Tech Stack:** Python 3.14, pytest, the existing `extraction.call_llm` seam, Neo4j via the existing transaction helpers (mocked in tests).

Spec: `docs/superpowers/specs/2026-12-10-extraction-redesign-design.md` §6.1 (steps 4, 5, 5b, 8), §6.3, §6.4, §6.6, §6.8, §7.4, §7.6, §8.1. Roadmap: `docs/superpowers/plans/2026-12-11-schema-led-extraction-roadmap.md` (P4 is split into P4a, this plan, and P4b).

---

## Scope

**In P4a**

- `extraction: open | linking` in a schema (default `open`); `domains validate` refuses any other value.
- Candidates per chunk (§6.3 items 1, 2, 4): vocabulary entries (accepted and pending) of `name` classes whose forms occur in the chunk, the narrator first, capped at 60 with the cap hit logged.
- Call 1 (linking) and call 2 (relationships) prompts built from the schema only; part classes never offered.
- Code checks (§6.8): span, link, class, admission at extraction (proposed names), described people only as an occasion's `who` (B7), declared type, declared relationship for the pair and role, endpoint resolution, derivation (`stated` needs its context sentence in the chunk, else `inferred`; text through preprocess or page repair → `interpreted`).
- Drop log: per-chunk drops kept in the chunk JSON, merged per document into `logs/extraction-debug/<domain>/<folder>/drops.json`, counts on the job file row and in `job-status`.
- Occasion contract (§7.4): name + type, `when` resolved by code first (C6, `_valid_time_source: phrase | model`), undated occasions keep precision `none`, `who`/`where`/`about`/`why` as relationships carrying their declared role.
- `_derivation` on relationships (staging, `ASSERTS_RELATION`) and occasion observations; merged onto `RELATES_TO` (`_derivation`, `stated_count`, `inferred_count`, `role`).
- Linked entities carry `_vocabulary_id`; proposed and described names carry `_scope: document`.
- Delete `artmind/experiments/` and its three hooks in `ingest.py`, and the two study scripts that import it.

**Deferred to P4b (roadmap)**

- Document-scoped names as candidates for later chunks (§6.3 item 3; chunks run in parallel, so this needs a second pass).
- Proposed-name variant folding by code and the narrowed canonicalisation call (C3, §6.7), including described person → named person same-as edges. In P4a a linking-mode document makes **no** `canonicalize_document` call; the document-entity fold still runs.
- Rekeying staging after vocabulary review decisions, promotion of document-scoped names (C1c), pending names in `ingest sync` / `job-status`, replacing `canonicalize.retrieve_vocabulary` / `named_classes` for every caller, the dotted-child vocabulary decision, the alias-equals-another-name check, narrowing `vocabulary propose`'s broad `except`.
- Occasion `:Entity` `_derivation` merge (the projection's entity aggregation) — P4b, beside the rekey work in the same module. P4a merges onto `RELATES_TO` only.

**Not here:** parts (P5), readers (P6), `extraction check` (P7), schema rewrites (P8). Existing schemas stay `open` and extract exactly as today (a byte-for-byte prompt test guards it).

## File structure

| File | Responsibility |
|---|---|
| `artmind/linking/__init__.py` | Package docstring only. |
| `artmind/linking/candidates.py` | `Candidate`, `build(chunk_text, vocab, schema, cap=)` → `(candidates, capped)`. Pure. |
| `artmind/linking/dates.py` | `When`, `resolve(phrase, anchor, model_value=, words=)`, `relative_words(schema)`. Pure. |
| `artmind/linking/prompts.py` | `call1(text, schema, candidates)`, `call2(text, schema, entities)`, `role_slots(schema, occasion_class)`. Pure. |
| `artmind/linking/check.py` | `Drops`, `check_links(...)`, `check_relationships(...)`, `sentence(...)`, `declared_direction(...)`. Pure. |
| `artmind/schema_validate.py` | `EXTRACTION_MODES`, `extraction_mode(schema)`, validation of `extraction:`. |
| `artmind/ingest.py` | Linking branch in `extract_kg` / `_process_chunk`; `_build_observations` honours `_when` and copies linking fields; drops merged and written; experiment hooks removed. |
| `artmind/jobs.py`, `artmind/db.py` | `drops` column on `ingestion_job_files`, written and shown like `failed_chunks`. |
| `artmind/projection.py` | `RELATES_TO` carries `role`, `_derivation`, `stated_count`, `inferred_count`. |
| Tests | `test/test_linking_candidates.py`, `test_linking_dates.py`, `test_linking_prompts.py`, `test_linking_check.py`, `test_linking_extract_kg.py`, `test_linking_projection.py`, additions to `test/test_schema_validate*.py`. |

Shared test fixtures live in `test/_linking.py` (Task 1) so every task uses the same synthetic schema and vocabulary. All names are invented.

---

### Task 1: `extraction:` switch and the shared test fixtures

**Files:**
- Create: `artmind/linking/__init__.py`, `test/_linking.py`, `test/test_linking_mode.py`
- Modify: `artmind/schema_validate.py` (beside `class_admit`, and the top-level key validation in `validate_schema`)

- [ ] **Step 1: Write the shared fixtures**

`test/_linking.py`:

```python
"""Synthetic schema and vocabulary for the linking tests. Every name is invented."""
from artmind.vocabulary.model import Entry, Vocabulary

SCHEMA = {
    "domain": "journal",
    "extraction": "linking",
    "entity_types": {
        "PERSON": {
            "kind": "recurrent", "identity": "name", "description": "A person.",
            "relates_to": {
                "EVENT": [{"name": "PARTICIPATES_IN", "role": "who"}],
                "PERSON": ["KNOWS"],
                "PLACE": ["LIVES_IN"],
                "EMOTION": ["FEELS"],
            },
        },
        "PLACE": {"kind": "recurrent", "identity": "name", "description": "A place."},
        "EVENT": {
            "kind": "occurrent", "identity": "occasion", "description": "Something that happened.",
            "types": {"meeting": {"family": "work"}, "trip": {"family": "travel"}},
            "properties": {"held_on": {"temporal": "valid_from"}},
            "relates_to": {
                "PLACE": [{"name": "OCCURS_AT", "role": "where"}],
                "EVENT": [{"name": "CAUSED_BY", "role": "why"}],
            },
        },
        "EMOTION": {"identity": "category", "description": "A feeling.", "types": ["joy", "anxiety"]},
        "CLAUSE": {"identity": "part", "description": "A numbered clause."},
    },
}


def vocabulary() -> Vocabulary:
    return Vocabulary("journal", [
        Entry("v-00000001", "Mara Quill", "PERSON", "accepted", aliases=["Mara"]),
        Entry("v-00000002", "Tobin Vale", "PERSON", "pending"),
        Entry("v-00000003", "Northwind Harbour", "PLACE", "accepted"),
        Entry("v-00000004", "Ash Ren", "PERSON", "accepted", narrator=True),
        Entry("v-00000005", "Old Name", "PERSON", "rejected"),
    ])
```

- [ ] **Step 2: Write the failing test**

`test/test_linking_mode.py`:

```python
from artmind.schema_validate import EXTRACTION_MODES, extraction_mode, validate_schema
from _linking import SCHEMA


def test_default_is_open():
    assert extraction_mode({"entity_types": {}}) == "open"
    assert extraction_mode(None) == "open"


def test_linking_is_read():
    assert extraction_mode(SCHEMA) == "linking"
    assert EXTRACTION_MODES == ("open", "linking")


def test_bad_value_is_an_error():
    bad = {**SCHEMA, "extraction": "closed"}
    errors = validate_schema(bad, "journal")
    assert any("extraction" in e and "closed" in e for e in errors)


def test_linking_schema_validates():
    assert not [e for e in validate_schema(SCHEMA, "journal") if "extraction" in e]
```

- [ ] **Step 3: Run it to see it fail**

Run: `uv run --group dev pytest test/test_linking_mode.py -q`
Expected: FAIL with `ImportError: cannot import name 'EXTRACTION_MODES'`.

Check `validate_schema`'s real signature first (`git grep -n "def validate_schema" artmind/schema_validate.py`); if it takes other arguments or returns a different shape, adapt the test calls, not the function.

- [ ] **Step 4: Implement**

`artmind/linking/__init__.py`:

```python
"""Schema-led extraction (spec 2026-12-10 §6.3-§6.8): candidates from the domain vocabulary,
the linking and relationships calls, and the code checks with their drop log. Pure modules;
`ingest.extract_kg` wires them in when a schema says `extraction: linking`."""
```

In `artmind/schema_validate.py`, beside `class_admit`:

```python
#: How a schema's chunks are extracted (spec 2026-12-10 §6.4): today's open prompts, or
#: vocabulary linking (two calls per chunk). `linking` becomes the only mode in P8.
EXTRACTION_MODES = ("open", "linking")


def extraction_mode(schema: dict | None) -> str:
    """The schema's `extraction:` value; `open` when absent or unreadable (validate reports it)."""
    value = schema.get("extraction") if isinstance(schema, dict) else None
    return value if value in EXTRACTION_MODES else "open"
```

In `validate_schema`, where other top-level keys are checked, add:

```python
    mode = schema.get("extraction")
    if mode is not None and mode not in EXTRACTION_MODES:
        errors.append(f"{label}.extraction: {mode!r} is not one of {', '.join(EXTRACTION_MODES)}")
```

(use the function's own name for its label/prefix variable; match the neighbouring messages' style).

- [ ] **Step 5: Run the test and the schema tests**

Run: `uv run --group dev pytest test/test_linking_mode.py test/test_schema_validate*.py -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add artmind/linking/__init__.py artmind/schema_validate.py test/_linking.py test/test_linking_mode.py
git commit -m "feat(linking): extraction mode switch in the schema"
```

---

### Task 2: Candidates per chunk

**Files:**
- Create: `artmind/linking/candidates.py`, `test/test_linking_candidates.py`

- [ ] **Step 1: Write the failing test**

```python
from artmind.linking.candidates import CANDIDATE_CAP, build
from artmind.vocabulary.model import Entry, Vocabulary
from _linking import SCHEMA, vocabulary


def names(cands):
    return [c.name for c in cands]


def test_narrator_first_then_forms_found_in_the_chunk():
    cands, capped = build("Mara and Tobin Vale walked to Northwind Harbour.", vocabulary(), SCHEMA)
    assert names(cands)[0] == "Ash Ren"
    assert set(names(cands)) == {"Ash Ren", "Mara Quill", "Tobin Vale", "Northwind Harbour"}
    assert [c.number for c in cands] == [1, 2, 3, 4]
    assert capped is False


def test_rejected_and_absent_entries_are_left_out():
    cands, _ = build("Old Name stayed home.", vocabulary(), SCHEMA)
    assert names(cands) == ["Ash Ren"]


def test_initial_form_matches():
    cands, _ = build("Lunch with Tobin V today.", vocabulary(), SCHEMA)
    assert "Tobin Vale" in names(cands)


def test_whole_words_only():
    cands, _ = build("Marathon training.", vocabulary(), SCHEMA)
    assert "Mara Quill" not in names(cands)


def test_only_name_classes():
    vocab = Vocabulary("journal", [Entry("v-1", "Anxiety", "EMOTION", "accepted")])
    cands, _ = build("Anxiety again.", vocab, SCHEMA)
    assert cands == []


def test_cap_keeps_longest_matches_and_reports_it():
    entries = [Entry(f"v-{i:08d}", f"Person{i} Surname", "PERSON", "accepted") for i in range(70)]
    text = " ".join(f"Person{i} Surname." for i in range(70))
    cands, capped = build(text, Vocabulary("journal", entries), SCHEMA, cap=10)
    assert len(cands) == 10 and capped is True
    assert CANDIDATE_CAP == 60


def test_accepted_before_pending_at_equal_length():
    vocab = Vocabulary("journal", [
        Entry("v-a", "Kit Moor", "PERSON", "pending"),
        Entry("v-b", "Kit Moss", "PERSON", "accepted"),
    ])
    cands, _ = build("Kit Moor and Kit Moss.", vocab, SCHEMA, cap=1)
    assert names(cands) == ["Kit Moss"]
```

- [ ] **Step 2: Run it to see it fail**

Run: `uv run --group dev pytest test/test_linking_candidates.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'artmind.linking.candidates'`.

- [ ] **Step 3: Implement**

`artmind/linking/candidates.py`:

```python
"""Candidate names for one chunk (spec 2026-12-10 §6.3): the domain-vocabulary entries the
linking call may link a mention to. Deterministic for a given vocabulary and chunk text, which
is what keeps re-extraction stable. No retrieval, no I/O."""
from __future__ import annotations

from dataclasses import dataclass

from artmind.vocabulary.forms import initial_form, normalise, occurs
from artmind.vocabulary.model import Entry, Vocabulary, classes

#: Most candidates offered to one call (spec §6.3 item 4; tuned in V3).
CANDIDATE_CAP = 60
_LIVE = ("accepted", "pending")


@dataclass(frozen=True)
class Candidate:
    number: int
    entry_id: str
    name: str
    entity_class: str
    aliases: tuple[str, ...]
    narrator: bool
    forms: frozenset[str]


def _forms(entry: Entry) -> set[str]:
    forms = set(entry.forms())
    derived = initial_form(entry.name)
    if derived:
        forms.add(derived)
    return forms


def build(chunk_text: str, vocab: Vocabulary, schema: dict, *, cap: int = CANDIDATE_CAP
          ) -> tuple[list[Candidate], bool]:
    """`(candidates, capped)`: the narrator first (when its class is a vocabulary class), then
    every accepted or pending entry of a `name` class one of whose forms occurs in the chunk as
    whole words, longest matching form first, accepted before pending, then by name. Numbered
    from 1. `capped` says entries were left out by `cap`."""
    allowed = set(classes(schema))
    text = normalise(chunk_text)
    chosen: list[Entry] = []
    narrator = vocab.narrator()
    if narrator and narrator.entity_class in allowed:
        chosen.append(narrator)
    hits = []
    for entry in vocab.entries:
        if entry.status not in _LIVE or entry.entity_class not in allowed or entry in chosen:
            continue
        matched = [f for f in _forms(entry) if occurs(f, text)]
        if matched:
            hits.append((-max(len(f) for f in matched), _LIVE.index(entry.status), entry.name.casefold(), entry))
    hits.sort(key=lambda h: h[:3])
    room = max(cap - len(chosen), 0)
    chosen += [h[3] for h in hits[:room]]
    return [
        Candidate(i, e.id, e.name, e.entity_class, tuple(e.aliases), e.narrator, frozenset(_forms(e)))
        for i, e in enumerate(chosen, start=1)
    ], len(hits) > room
```

- [ ] **Step 4: Run the test**

Run: `uv run --group dev pytest test/test_linking_candidates.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add artmind/linking/candidates.py test/test_linking_candidates.py
git commit -m "feat(linking): candidate names per chunk from the domain vocabulary"
```

---

### Task 3: Relative dates resolved by code

**Files:**
- Create: `artmind/linking/dates.py`, `test/test_linking_dates.py`

`temporal.parse_valid(value)` returns `ValidTime(start, end, precision, time_of_day)` (`end` exclusive) or None and never raises; use it for absolute forms. Relative patterns resolve against an anchor ISO date (`temporal.relative_anchor_date`). Words are English by default and overridable per schema through `temporal.relative_words` (cross-plan rule).

- [ ] **Step 1: Write the failing test**

```python
import pytest

from artmind.linking.dates import DEFAULT_WORDS, When, relative_words, resolve

ANCHOR = "2025-03-12"  # a Wednesday


@pytest.mark.parametrize("phrase,start,precision", [
    ("today", "2025-03-12", "day"),
    ("yesterday", "2025-03-11", "day"),
    ("tomorrow", "2025-03-13", "day"),
    ("3 days ago", "2025-03-09", "day"),
    ("two weeks ago", "2025-02-26", "day"),
    ("in 2 days", "2025-03-14", "day"),
    ("5 days later", "2025-03-17", "day"),
    ("last Monday", "2025-03-10", "day"),
    ("next Monday", "2025-03-17", "day"),
    ("this Friday", "2025-03-14", "day"),
    ("on Tuesday", "2025-03-11", "day"),
    ("Wednesday", "2025-03-12", "day"),
    ("last month", "2025-02-01", "month"),
    ("next year", "2026-01-01", "year"),
    ("in March", "2025-03-01", "month"),
    ("2 months ago", "2025-01-01", "month"),
])
def test_relative_patterns(phrase, start, precision):
    w = resolve(phrase, ANCHOR)
    assert (w.valid_from, w.precision, w.source) == (start, precision, "phrase")


def test_absolute_dates_need_no_anchor():
    w = resolve("14 March 2024", None)
    assert (w.valid_from, w.precision, w.source) == ("2024-03-14", "day", "phrase")


def test_last_week_is_a_range():
    w = resolve("last week", ANCHOR)
    assert (w.valid_from, w.valid_to, w.precision) == ("2025-03-03", "2025-03-10", "day")


def test_model_value_is_the_fallback_and_marked():
    w = resolve("after the holidays", ANCHOR, model_value="2025-01-06")
    assert (w.valid_from, w.source) == ("2025-01-06", "model")


def test_no_anchor_no_model_stays_undated():
    w = resolve("last Monday", None)
    assert w == When("last Monday", None, None, "none", None, "")


def test_empty_phrase():
    assert resolve("", ANCHOR).precision == "none"


def test_words_override_from_schema():
    words = relative_words({"temporal": {"relative_words": {"yesterday": ["gestern"]}}})
    assert resolve("gestern", ANCHOR, words=words).valid_from == "2025-03-11"
    assert "yesterday" not in words["yesterday"]
    assert DEFAULT_WORDS["yesterday"] == ("yesterday",)
```

Before running, check `parse_valid("14 March 2024")` gives day precision (`uv run --group dev python -c "from artmind.temporal import parse_valid; print(parse_valid('14 March 2024'))"`); if it does not parse that form, use a form it does parse in the test.

- [ ] **Step 2: Run it to see it fail**

Run: `uv run --group dev pytest test/test_linking_dates.py -q`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement**

`artmind/linking/dates.py`:

```python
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
}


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
            if key in words and isinstance(value, list) and value:
                words[key] = tuple(str(v).casefold() for v in value)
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
    m = re.fullmatch(rf"(?:{_alt(words, 'in')} )?(?P<mon>{_alt(words, 'months')})", t)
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
        except ValueError:
            found = None
        if found is not None:
            return found
    model = parse_valid(model_value) if model_value else None
    if model is not None:
        return When(phrase, model.start, model.end, model.precision, model.time_of_day, "model")
    return _undated(phrase)
```

If `parse_valid` accepts bare weekday or month names (it may read "March" as a month of an unknown year), the absolute branch would take them first: check with `parse_valid("Monday")`, `parse_valid("in March")`, `parse_valid("March")`. If any returns a value, run `_relative` **before** `parse_valid` for phrases containing no digit, and say so in the docstring.

- [ ] **Step 4: Run the test**

Run: `uv run --group dev pytest test/test_linking_dates.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add artmind/linking/dates.py test/test_linking_dates.py
git commit -m "feat(linking): occasion dates resolved by code, model as marked fallback"
```

---

### Task 4: The two prompts

**Files:**
- Create: `artmind/linking/prompts.py`, `test/test_linking_prompts.py`

The prompts are built from the schema only: classes by identity kind (part classes never shown), each class's description and declared types, the candidates, and the relationship names with their roles. No class, predicate or word is hard-coded.

- [ ] **Step 1: Write the failing test**

```python
import json
import re

from artmind.linking.candidates import build
from artmind.linking.prompts import call1, call2, role_slots
from _linking import SCHEMA, vocabulary

TEXT = "Mara met Tobin Vale at Northwind Harbour last Monday. I felt anxious."


def test_role_slots_read_both_sides():
    slots = role_slots(SCHEMA, "EVENT")
    assert ("PERSON", "PARTICIPATES_IN") in slots["who"]
    assert ("PLACE", "OCCURS_AT") in slots["where"]
    assert ("EVENT", "CAUSED_BY") in slots["why"]
    assert slots["about"] == []


def test_call1_lists_classes_candidates_and_roles():
    cands, _ = build(TEXT, vocabulary(), SCHEMA)
    p = call1(TEXT, SCHEMA, cands)
    num = {c.name: c.number for c in cands}
    assert num["Ash Ren"] == 1 and "C1 PERSON Ash Ren" in p and "NARRATOR" in p
    assert f"C{num['Mara Quill']} PERSON Mara Quill" in p and "also: Mara" in p
    assert "EVENT" in p and "meeting" in p and "trip" in p
    assert "EMOTION" in p and "anxiety" in p
    assert "PARTICIPATES_IN" in p and "OCCURS_AT" in p
    assert "CLAUSE" not in p  # a part class is never offered
    assert TEXT in p
    assert '"mentions"' in p and '"occasions"' in p


def test_call1_carries_no_hard_coded_class_names():
    other = {"entity_types": {"ACTOR": {"identity": "name", "description": "x"}}}
    p = call1("text", other, [])
    for word in ("PERSON", "PLACE", "EVENT", "EMOTION"):
        assert word not in p


def test_call2_lists_ids_and_declared_pairs():
    entities = [
        {"id": "m1", "name": "Mara Quill", "entity_class": "PERSON"},
        {"id": "m2", "name": "Northwind Harbour", "entity_class": "PLACE"},
        {"id": "o1", "name": "harbour meeting", "entity_class": "EVENT", "type": "meeting"},
    ]
    p = call2(TEXT, SCHEMA, entities)
    assert "m1 PERSON Mara Quill" in p and "o1 EVENT harbour meeting (meeting)" in p
    assert "PERSON -> PLACE: LIVES_IN" in p
    assert "EVENT -> EVENT: CAUSED_BY" in p
    assert "every pair" in p.casefold()
    assert TEXT in p


def test_prompts_are_stable():
    cands, _ = build(TEXT, vocabulary(), SCHEMA)
    assert call1(TEXT, SCHEMA, cands) == call1(TEXT, SCHEMA, cands)
```

- [ ] **Step 2: Run it to see it fail**

Run: `uv run --group dev pytest test/test_linking_prompts.py -q`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement**

`artmind/linking/prompts.py`:

```python
"""The linking call and the relationships call (spec 2026-12-10 §6.4), built from the schema
alone. Part classes are never offered (a class is found one way only, §7.1)."""
from __future__ import annotations

from artmind.schema_validate import ROLES, class_identity, class_types, relationship_entries


def _types(schema: dict) -> dict:
    t = schema.get("entity_types") if isinstance(schema, dict) else None
    return t if isinstance(t, dict) else {}


def _by_kind(schema: dict, kind: str) -> list[str]:
    return [c for c in _types(schema) if class_identity(schema, c) == kind]


def _pairs(schema: dict) -> list[tuple[str, str, str, str | None]]:
    """(source class, target class, relationship name, role) for every declared entry."""
    out = []
    for src, decl in _types(schema).items():
        targets = decl.get("relates_to") if isinstance(decl, dict) else None
        for dst, entries in (targets.items() if isinstance(targets, dict) else []):
            for e in relationship_entries(entries):
                out.append((src, str(dst), e.name, e.role))
    return out


def role_slots(schema: dict, occasion_class: str) -> dict[str, list[tuple[str, str]]]:
    """For each role, the (other class, relationship name) pairs declared with that role between
    `occasion_class` and another class, declared on either side."""
    slots: dict[str, list[tuple[str, str]]] = {r: [] for r in ROLES}
    for src, dst, name, role in _pairs(schema):
        if role and occasion_class in (src, dst):
            other = dst if src == occasion_class else src
            if (other, name) not in slots[role]:
                slots[role].append((other, name))
    return slots


def _describe(schema: dict, cls: str) -> str:
    decl = _types(schema).get(cls) or {}
    line = f"  {cls}: {str(decl.get('description') or '').strip()}"
    types = class_types(decl)
    return line + (f"  types: {', '.join(types)}" if types else "")


def call1(text: str, schema: dict, candidates) -> str:
    names = _by_kind(schema, "name")
    categories = _by_kind(schema, "category")
    occasions = _by_kind(schema, "occasion")
    rows = []
    for c in candidates:
        bits = [f"C{c.number} {c.entity_class} {c.name}"]
        if c.aliases:
            bits.append("also: " + " | ".join(c.aliases))
        if c.narrator:
            bits.append('[NARRATOR: the writer; "I", "me", "my" refer to this entity]')
        rows.append("  " + "  ".join(bits))
    role_lines = []
    for occ in occasions:
        for role, pairs in role_slots(schema, occ).items():
            if pairs:
                role_lines.append(f"  {occ} {role}: " + "; ".join(f"{other} via {name}" for other, name in pairs))
    sections = [
        "You link mentions in a text to a fixed list of known entities, record the occasions the text "
        "describes, and label the states it expresses. Do not invent names for known entities.",
        "NAMED CLASSES (mentions of these):\n" + "\n".join(_describe(schema, c) for c in names),
        "KNOWN ENTITIES (link to these by id):\n" + ("\n".join(rows) or "  (none)"),
    ]
    if categories:
        sections.append("LABEL CLASSES (pick a label from the class's list):\n"
                        + "\n".join(_describe(schema, c) for c in categories))
    if occasions:
        sections.append("OCCASION CLASSES (things that happened, or are planned):\n"
                        + "\n".join(_describe(schema, c) for c in occasions))
        if role_lines:
            sections.append("OCCASION ROLES (role: other class via relationship name):\n" + "\n".join(role_lines))
    sections.append(f"TEXT:\n<<<\n{text}\n>>>")
    sections.append(
        "Rules:\n"
        "- A mention is a span copied exactly from TEXT. Link it to a known entity id (C<n>) when it refers to "
        "one: by name, alias, nickname, or \"I/me/my\" for the narrator.\n"
        "- A named thing of a named class that is not in the list is \"proposed\", with its name as written "
        "and its class. Never propose a pronoun, a generic noun or a file name.\n"
        "- A person described but not named (\"a man in a grey suit\") is \"described\", and only as the who "
        "of an occasion.\n"
        "- One entry per distinct entity (its first mention).\n"
        "- A label is a state the text expresses; give the class, a value from its list and the mention it "
        "belongs to (who felt it) when the text says.\n"
        "- An occasion: what (a short name of what happened, never only its type), type (from its class's "
        "list), when (the date phrase as written, or omit; also your own ISO date for it as when_iso if you "
        "can tell), and its roles who/where/about/why, each a list of {\"ref\": mention or occasion id, "
        "\"rel\": the relationship name for that role}. A first-person occasion's who includes the narrator. "
        "Something planned for later is an occasion with a future when or none.\n"
        "- context: the sentence of TEXT it comes from, copied exactly. derivation: \"stated\" when TEXT "
        "says it, \"inferred\" when you conclude it.\n"
    )
    sections.append(
        'Return JSON only:\n'
        '{"mentions": [{"m": 1, "span": "<exact>", "link": "@Mara Quill"}, '
        '{"m": 2, "span": "<exact>", "proposed": {"name": "<as written>", "class": "<CLASS>"}}, '
        '{"m": 3, "span": "<exact>", "described": {"class": "<CLASS>"}}],\n'
        ' "labels": [{"class": "<CLASS>", "value": "<from its list>", "of": 1, "span": "<exact or omit>"}],\n'
        ' "occasions": [{"o": 1, "class": "<CLASS>", "what": "<short name>", "type": "<from list>", '
        '"when": "<as written>", "when_iso": "<YYYY-MM-DD or omit>", '
        '"who": [{"ref": "m1", "rel": "<REL>"}], "where": [], "about": [], "why": [], '
        '"context": "<sentence>", "derivation": "stated"}]}'
    )
    return "\n\n".join(sections)


def call2(text: str, schema: dict, entities: list[dict]) -> str:
    rows = []
    for e in entities:
        t = f" ({e['type']})" if e.get("type") else ""
        rows.append(f"  {e['id']} {e['entity_class']} {e['name']}{t}")
    pairs = {}
    for src, dst, name, _role in _pairs(schema):
        pairs.setdefault((src, dst), []).append(name)
    pair_lines = [f"  {a} -> {b}: {', '.join(names)}" for (a, b), names in pairs.items()]
    return "\n\n".join([
        "You record the relationships a text states or clearly implies between the entities and "
        "occasions already found in it.",
        "ENTITIES AND OCCASIONS (by id):\n" + ("\n".join(rows) or "  (none)"),
        "RELATIONSHIP NAMES (source class -> target class: names; use only these, in this direction):\n"
        + ("\n".join(pair_lines) or "  (none)"),
        f"TEXT:\n<<<\n{text}\n>>>",
        "Rules:\n"
        "- Cover every pair the text relates, entity by entity; a pair may have several relationships.\n"
        "- Give at least one relationship for each entity where the text gives one.\n"
        "- Occasions may relate to each other.\n"
        "- context: the sentence of TEXT it comes from, copied exactly. derivation: \"stated\" when TEXT "
        "says it, \"inferred\" when you conclude it.",
        'Return JSON only:\n{"relationships": [{"source": "m1", "target": "o1", "name": "<NAME>", '
        '"derivation": "stated", "context": "<sentence>"}]}',
    ])
```

- [ ] **Step 4: Run the test**

Run: `uv run --group dev pytest test/test_linking_prompts.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add artmind/linking/prompts.py test/test_linking_prompts.py
git commit -m "feat(linking): linking and relationships prompts from the schema"
```

---

### Task 5: Checking the linking answer

**Files:**
- Create: `artmind/linking/check.py`, `test/test_linking_check.py`

`check_links` turns one or more call-1 answers (several when a cut-off answer split the chunk; ids are prefixed per answer) into entities in the shape `extract_kg` already handles (`id`, `name`, `entity_class`, `type`, `context` list, `aliases`) plus the linking fields, and role edges in the relationships shape (`source_id`, `source_name`, `target_id`, `target_name`, `rel_type`) plus `role`, `_derivation`, `context`. Every rejection goes to `Drops`.

- [ ] **Step 1: Write the failing test**

```python
from artmind.linking.candidates import build
from artmind.linking.check import Drops, check_links, declared_direction, sentence
from _linking import SCHEMA, vocabulary

TEXT = ("Mara met Tobin Vale at Northwind Harbour last Monday. A man in a grey suit watched. "
        "I felt anxious about it.")
ANCHOR = "2025-03-12"


def run(answer, *, text=TEXT, interpreted=False, stems=("journal_note",)):
    """Answers name a candidate as "@<entry name>"; mapped here to its C<n> (numbers depend on
    match length, so tests never hard-code them)."""
    cands, _ = build(text, vocabulary(), SCHEMA)
    number = {c.name: c.number for c in cands}
    mentions = answer.get("mentions") if isinstance(answer, dict) else None
    for m in mentions if isinstance(mentions, list) else []:
        if isinstance(m, dict) and str(m.get("link", "")).startswith("@"):
            m["link"] = f"C{number[m['link'][1:]]}"
    return check_links([answer], text, SCHEMA, cands, anchor=ANCHOR, stems=stems, interpreted=interpreted)


def by_name(entities):
    return {e["name"]: e for e in entities}


def test_linked_mention_takes_the_entry_name_and_id():
    ents, edges, drops = run({"mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}]})
    e = by_name(ents)["Mara Quill"]
    assert e["entity_class"] == "PERSON" and e["_vocabulary_id"] == "v-00000001"
    assert e["aliases"] == ["Mara"] and e["context"] == ["Mara met Tobin Vale at Northwind Harbour last Monday."]
    assert drops.counts == {}


def test_span_not_in_text_is_dropped():
    _, _, drops = run({"mentions": [{"m": 1, "span": "Zed Unknown", "link": "@Mara Quill"}]})
    assert drops.counts == {"span_missing": 1}


def test_bad_candidate_number_is_dropped():
    _, _, drops = run({"mentions": [{"m": 1, "span": "Mara", "link": "C99"}]})
    assert drops.counts == {"bad_link": 1}


def test_span_must_be_a_form_of_the_linked_entry_unless_first_person():
    _, _, drops = run({"mentions": [{"m": 1, "span": "Tobin Vale", "link": "@Mara Quill"}]})
    assert drops.counts == {"bad_link": 1}
    ents, _, _ = run({"mentions": [{"m": 1, "span": "I", "link": "@Ash Ren"}]})
    assert by_name(ents)["Ash Ren"]["_vocabulary_id"] == "v-00000004"


def test_proposed_name_is_document_scoped():
    text = "Mara met Ilse Fern at the harbour."
    ents, _, drops = run({"mentions": [{"m": 1, "span": "Ilse Fern", "proposed": {"name": "Ilse Fern", "class": "PERSON"}}]}, text=text)
    e = by_name(ents)["Ilse Fern"]
    assert e["_scope"] == "document" and "_vocabulary_id" not in e and drops.counts == {}


def test_proposed_rejects_pronoun_filename_and_wrong_class():
    text = "She read journal_note and saw Ilse Fern."
    _, _, drops = run({"mentions": [
        {"m": 1, "span": "She", "proposed": {"name": "She", "class": "PERSON"}},
        {"m": 2, "span": "journal_note", "proposed": {"name": "journal_note", "class": "PERSON"}},
        {"m": 3, "span": "Ilse Fern", "proposed": {"name": "Ilse Fern", "class": "EVENT"}},
    ]}, text=text)
    assert drops.counts == {"not_admitted": 3}


def test_described_person_only_as_who():
    answer = {
        "mentions": [{"m": 3, "span": "A man in a grey suit", "described": {"class": "PERSON"}}],
        "occasions": [],
    }
    _, _, drops = run(answer)
    assert drops.counts == {"described_not_who": 1}
    answer["occasions"] = [{"o": 1, "class": "EVENT", "what": "watching the harbour", "type": "meeting",
                            "who": [{"ref": "m3", "rel": "PARTICIPATES_IN"}],
                            "context": "A man in a grey suit watched.", "derivation": "stated"}]
    ents, edges, drops = run(answer)
    e = by_name(ents)["A man in a grey suit"]
    assert e["_scope"] == "document" and e["_described"] is True
    assert [(x["source_name"], x["rel_type"], x["role"]) for x in edges] == [
        ("A man in a grey suit", "PARTICIPATES_IN", "who")]


def test_occasion_with_roles_date_type_and_derivation():
    answer = {
        "mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}, {"m": 2, "span": "Northwind Harbour", "link": "@Northwind Harbour"}],
        "occasions": [{"o": 1, "class": "EVENT", "what": "harbour meeting", "type": "meeting", "when": "last Monday",
                       "who": [{"ref": "m1", "rel": "PARTICIPATES_IN"}], "where": [{"ref": "m2", "rel": "OCCURS_AT"}],
                       "context": "Mara met Tobin Vale at Northwind Harbour last Monday.", "derivation": "stated"}],
    }
    ents, edges, drops = run(answer)
    occ = by_name(ents)["harbour meeting"]
    assert occ["entity_class"] == "EVENT" and occ["type"] == "meeting" and occ["_derivation"] == "stated"
    assert occ["_when"]["valid_from"] == "2025-03-10" and occ["_when"]["source"] == "phrase"
    got = {(x["source_name"], x["rel_type"], x["target_name"], x["role"]) for x in edges}
    assert got == {("Mara Quill", "PARTICIPATES_IN", "harbour meeting", "who"),
                   ("harbour meeting", "OCCURS_AT", "Northwind Harbour", "where")}
    assert all(x["_derivation"] == "stated" for x in edges)
    assert drops.counts == {}


def test_occasion_checks():
    answer = {
        "mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}],
        "occasions": [
            {"o": 1, "class": "EVENT", "what": "", "type": "meeting"},
            {"o": 2, "class": "EVENT", "what": "a party", "type": "party", "context": "not in the text",
             "derivation": "stated", "who": [{"ref": "m1", "rel": "KNOWS"}, {"ref": "m9", "rel": "PARTICIPATES_IN"}]},
            {"o": 3, "class": "PLACE", "what": "x"},
        ],
    }
    ents, edges, drops = run(answer)
    occ = by_name(ents)["a party"]
    assert occ["type"] == "" and occ["_derivation"] == "inferred"
    assert occ["_when"]["precision"] == "none"
    assert edges == []
    assert drops.counts == {"no_name": 1, "undeclared_type": 1, "downgraded": 1,
                            "undeclared_relationship": 1, "unlinked_endpoint": 1, "bad_class": 1}


def test_why_runs_from_the_occasion_holding_it():
    answer = {"occasions": [
        {"o": 1, "class": "EVENT", "what": "storm", "type": "trip"},
        {"o": 2, "class": "EVENT", "what": "harbour closed", "type": "trip",
         "why": [{"ref": "o1", "rel": "CAUSED_BY"}]},
    ]}
    _, edges, _ = run(answer)
    assert [(e["source_name"], e["rel_type"], e["target_name"], e["role"]) for e in edges] == [
        ("harbour closed", "CAUSED_BY", "storm", "why")]


def test_interpreted_text_marks_stated_items():
    answer = {"mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}],
              "occasions": [{"o": 1, "class": "EVENT", "what": "harbour meeting", "type": "meeting",
                             "context": "Mara met Tobin Vale at Northwind Harbour last Monday.", "derivation": "stated",
                             "who": [{"ref": "m1", "rel": "PARTICIPATES_IN"}]}]}
    ents, edges, _ = run(answer, interpreted=True)
    assert by_name(ents)["harbour meeting"]["_derivation"] == "interpreted"
    assert edges[0]["_derivation"] == "interpreted"


def test_labels_attach_to_declared_values_only():
    answer = {"mentions": [{"m": 1, "span": "I", "link": "@Ash Ren"}],
              "labels": [{"class": "EMOTION", "value": "Anxiety", "of": 1, "span": "anxious"},
                         {"class": "EMOTION", "value": "rage", "of": 1}]}
    ents, _, drops = run(answer)
    assert by_name(ents)["anxiety"]["entity_class"] == "EMOTION"
    assert drops.counts == {"undeclared_label": 1}


def test_split_answers_get_prefixed_ids():
    cands, _ = build(TEXT, vocabulary(), SCHEMA)
    mara = next(c.number for c in cands if c.name == "Mara Quill")
    a = {"mentions": [{"m": 1, "span": "Mara", "link": f"C{mara}"}]}
    ents, _, _ = check_links([a, a], TEXT, SCHEMA, cands, anchor=ANCHOR, stems=(), interpreted=False)
    assert sorted(e["id"] for e in ents) == ["a1_m1", "a2_m1"]


def test_garbage_shapes_are_dropped_not_raised():
    _, _, drops = run({"mentions": "nope", "occasions": [None, 3], "labels": {}})
    assert drops.counts.get("malformed", 0) >= 1


def test_helpers():
    assert sentence("One. Two words here. Three.", "words") == "Two words here."
    assert declared_direction(SCHEMA, "EVENT", "PERSON", "PARTICIPATES_IN") == ("PERSON", "EVENT")
    assert declared_direction(SCHEMA, "PERSON", "PLACE", "OCCURS_AT") is None
    d = Drops()
    d.add("x", item="a")
    d.extend(Drops.from_json(d.to_json()))
    assert d.counts == {"x": 2}
```

- [ ] **Step 2: Run it to see it fail**

Run: `uv run --group dev pytest test/test_linking_check.py -q`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement**

`artmind/linking/check.py` (first half; Task 6 adds `check_relationships`):

```python
"""Code checks on the linking and relationships answers (spec 2026-12-10 §6.8): nothing the
model says reaches staging unchecked, and every rejection is counted with its reason."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from artmind.linking.dates import relative_words, resolve
from artmind.schema_validate import (
    class_identity, class_types, relationship_entries, relationship_role, type_key,
)
from artmind.vocabulary.forms import PRONOUNS, is_filename_form, normalise, occurs
from artmind.vocabulary.model import classes

FIRST_PERSON = frozenset({"i", "me", "my", "mine", "myself"})
DERIVATIONS = ("stated", "inferred", "interpreted")


@dataclass
class Drops:
    counts: Counter = field(default_factory=Counter)
    items: list[dict] = field(default_factory=list)

    def add(self, reason: str, **detail) -> None:
        self.counts[reason] += 1
        self.items.append({"reason": reason, **{k: v for k, v in detail.items() if v not in (None, "")}})

    def extend(self, other: "Drops") -> None:
        self.counts.update(other.counts)
        self.items.extend(other.items)

    def to_json(self) -> dict:
        return {"counts": dict(self.counts), "items": list(self.items)}

    @classmethod
    def from_json(cls, raw) -> "Drops":
        raw = raw if isinstance(raw, dict) else {}
        return cls(Counter(raw.get("counts") or {}), list(raw.get("items") or []))


def sentence(text: str, span: str) -> str:
    """The sentence (or line) of `text` holding `span`, at most 400 characters; `span` itself
    when it is not found."""
    i = text.casefold().find(str(span).casefold())
    if i < 0:
        return str(span)
    start = max(text.rfind(".", 0, i), text.rfind("\n", 0, i)) + 1
    ends = [j for j in (text.find(".", i + len(span)), text.find("\n", i)) if j >= 0]
    end = min(ends) + 1 if ends else len(text)
    return text[start:end].strip()[:400]


def declared_direction(schema: dict, class_a: str, class_b: str, name: str) -> tuple[str, str] | None:
    """(source class, target class) as the schema declares relationship `name` between the two
    classes, either way round; None when undeclared."""
    types = schema.get("entity_types") if isinstance(schema, dict) else {}
    wanted = re.sub(r"[^A-Za-z0-9_]", "_", str(name)).upper()
    for src, dst in ((class_a, class_b), (class_b, class_a)):
        decl = (types or {}).get(src)
        targets = decl.get("relates_to") if isinstance(decl, dict) else None
        if isinstance(targets, dict) and any(e.name == wanted for e in relationship_entries(targets.get(dst))):
            return src, dst
    return None


def _derivation(item: dict, text_n: str, interpreted: bool, drops: Drops, what: str) -> str:
    said = item.get("derivation")
    value = said if said in ("stated", "inferred") else "inferred"
    if value == "stated":
        quote = normalise(item.get("context") or "")
        if not quote or quote not in text_n:
            drops.add("downgraded", item=what)
            value = "inferred"
    if value == "stated" and interpreted:
        value = "interpreted"
    return value


def _edge(src: dict, dst: dict, name: str, role: str | None, derivation: str, context: str) -> dict:
    return {"source_id": src["id"], "source_name": src["name"], "target_id": dst["id"],
            "target_name": dst["name"], "rel_type": name, "role": role, "_derivation": derivation,
            "context": context}


def check_links(answers: list, chunk_text: str, schema: dict, candidates, *, anchor: str | None,
                stems=(), interpreted: bool = False) -> tuple[list[dict], list[dict], Drops]:
    """`(entities, role_edges, drops)` from the linking answers of one chunk."""
    drops = Drops()
    text_n = normalise(chunk_text)
    name_classes = set(classes(schema))
    by_number = {c.number: c for c in candidates}
    words = relative_words(schema)
    entities: list[dict] = []
    edges: list[dict] = []
    multi = len(answers) > 1
    for a_no, answer in enumerate(answers, start=1):
        if not isinstance(answer, dict):
            drops.add("malformed", item="answer")
            continue
        prefix = f"a{a_no}_" if multi else ""
        mentions: dict[str, dict] = {}
        described: dict[str, dict] = {}
        for raw in _list(answer.get("mentions"), drops):
            ent = _mention(raw, chunk_text, text_n, by_number, name_classes, stems, drops)
            if ent is None:
                continue
            ent["id"] = f"{prefix}m{raw.get('m')}"
            (described if ent.get("_described") else mentions)[str(raw.get("m"))] = ent
        for raw in _list(answer.get("labels"), drops):
            ent = _label(raw, schema, chunk_text, drops)
            if ent is not None:
                ent["id"] = f"{prefix}l{len(entities) + 1}"
                entities.append(ent)
        occasions: dict[str, dict] = {}
        pending_roles = []
        for raw in _list(answer.get("occasions"), drops):
            occ = _occasion(raw, schema, chunk_text, text_n, anchor, words, interpreted, drops)
            if occ is None:
                continue
            occ["id"] = f"{prefix}o{raw.get('o')}"
            occasions[str(raw.get("o"))] = occ
            pending_roles.append((raw, occ))
        used_described: set[str] = set()
        for raw, occ in pending_roles:
            for role in ("who", "where", "about", "why"):
                for ref in _list(raw.get(role), drops):
                    edge = _role_edge(ref, role, occ, mentions, described, occasions, schema, drops)
                    if edge is not None:
                        edges.append(edge)
                        if role == "who" and str(ref.get("ref", "")).lstrip("m") in described:
                            used_described.add(str(ref.get("ref", "")).lstrip("m"))
        for key, ent in described.items():
            if key in used_described:
                entities.append(ent)
            else:
                drops.add("described_not_who", item=ent["name"])
        entities.extend(mentions.values())
        entities.extend(occasions.values())
    return entities, edges, drops


def _list(value, drops: Drops) -> list[dict]:
    if value is None:
        return []
    if not isinstance(value, list):
        drops.add("malformed", item=type(value).__name__)
        return []
    out = []
    for v in value:
        if isinstance(v, dict):
            out.append(v)
        else:
            drops.add("malformed", item=type(v).__name__)
    return out


def _mention(raw, chunk_text, text_n, by_number, name_classes, stems, drops) -> dict | None:
    span = str(raw.get("span") or "").strip()
    sn = normalise(span)
    if not sn or not occurs(sn, text_n):
        drops.add("span_missing", item=span)
        return None
    context = [sentence(chunk_text, span)]
    link = str(raw.get("link") or "").strip()
    if link:
        m = re.fullmatch(r"C(\d+)", link)
        cand = by_number.get(int(m.group(1))) if m else None
        if cand is None or not (sn in cand.forms or (cand.narrator and sn in FIRST_PERSON)):
            drops.add("bad_link", item=span)
            return None
        return {"name": cand.name, "entity_class": cand.entity_class, "type": "", "context": context,
                "aliases": [span] if sn != normalise(cand.name) and sn not in FIRST_PERSON else [],
                "_vocabulary_id": cand.entry_id}
    for key, extra in (("proposed", {}), ("described", {"_described": True})):
        spec = raw.get(key)
        if isinstance(spec, dict):
            cls = str(spec.get("class") or "").upper()
            name = str(spec.get("name") or span).strip() if key == "proposed" else span
            bad = (cls not in name_classes or sn in PRONOUNS or sn in FIRST_PERSON
                   or (key == "proposed" and (is_filename_form(name, stems) or not occurs(normalise(name), text_n))))
            if bad:
                drops.add("not_admitted", item=name)
                return None
            return {"name": name, "entity_class": cls, "type": "", "context": context, "aliases": [],
                    "_scope": "document", **extra}
    drops.add("malformed", item=span)
    return None


def _label(raw, schema, chunk_text, drops) -> dict | None:
    cls = str(raw.get("class") or "").upper()
    decl = (schema.get("entity_types") or {}).get(cls)
    if class_identity(schema, cls) != "category" or not isinstance(decl, dict):
        drops.add("bad_class", item=cls)
        return None
    wanted = type_key(raw.get("value") or "")
    match = next((v for v in class_types(decl) if type_key(v) == wanted), None)
    if match is None:
        drops.add("undeclared_label", item=str(raw.get("value")))
        return None
    span = str(raw.get("span") or "")
    return {"name": match, "entity_class": cls, "type": "",
            "context": [sentence(chunk_text, span)] if span else [], "aliases": [],
            "_label_of": raw.get("of")}


def _occasion(raw, schema, chunk_text, text_n, anchor, words, interpreted, drops) -> dict | None:
    cls = str(raw.get("class") or "").upper()
    decl = (schema.get("entity_types") or {}).get(cls)
    if class_identity(schema, cls) != "occasion" or not isinstance(decl, dict):
        drops.add("bad_class", item=cls)
        return None
    what = str(raw.get("what") or "").strip()
    if not what:
        drops.add("no_name", item=cls)
        return None
    declared = class_types(decl)
    typ = next((t for t in declared if type_key(t) == type_key(raw.get("type") or "")), "")
    if raw.get("type") and not typ:
        drops.add("undeclared_type", item=str(raw.get("type")))
    when = resolve(raw.get("when"), anchor, model_value=raw.get("when_iso"), words=words)
    context = str(raw.get("context") or "")
    return {"name": what, "entity_class": cls, "type": typ, "aliases": [],
            "context": [context] if context else [],
            "_derivation": _derivation(raw, text_n, interpreted, drops, what),
            "_when": when.to_json(), "_interpreted": interpreted}


def _role_edge(ref, role, occ, mentions, described, occasions, schema, drops) -> dict | None:
    key = str(ref.get("ref") or "")
    other = None
    if key.startswith("o"):
        other = occasions.get(key[1:]) if role in ("about", "why") else None
    else:
        k = key.lstrip("m")
        other = mentions.get(k) or (described.get(k) if role == "who" else None)
    if other is None:
        drops.add("unlinked_endpoint", item=key)
        return None
    name = str(ref.get("rel") or "")
    direction = declared_direction(schema, other["entity_class"], occ["entity_class"], name)
    declared_role = relationship_role(schema, other["entity_class"], occ["entity_class"], name)
    if direction is None or declared_role != role:
        drops.add("undeclared_relationship", item=f"{other['entity_class']}-{name}-{occ['entity_class']}")
        return None
    rel = re.sub(r"[^A-Za-z0-9_]", "_", name).upper()
    if other["entity_class"] == occ["entity_class"]:
        src, dst = occ, other  # occasion -> occasion: the occasion holding the slot is the source
    else:
        src, dst = (other, occ) if direction[0] == other["entity_class"] else (occ, other)
    derivation = occ["_derivation"]
    return _edge(src, dst, rel, role, derivation, occ["context"][0] if occ["context"] else "")
```

Notes for the implementer:
- `PRONOUNS` must exist in `artmind/vocabulary/forms.py` (P3 Task 3 added it). If it is named differently, import the real name.
- The occasion's `_interpreted` key is internal to staging (used by Task 6 for call-2 relationships); drop it in `_build_observations` (Task 7).
- An occasion→occasion `why`/`about` role edge runs from the occasion holding the slot to the one it names (`test_why_runs_from_the_occasion_holding_it`).

- [ ] **Step 4: Run the test**

Run: `uv run --group dev pytest test/test_linking_check.py -q`
Expected: PASS. Where an expected drop count differs because two checks fire on one item, fix the code so each rejected item is counted once under its first failing check (the order in the §6.8 table), not the test.

- [ ] **Step 5: Commit**

```bash
git add artmind/linking/check.py test/test_linking_check.py
git commit -m "feat(linking): code checks on the linking answer, with a drop log"
```

---

### Task 6: Checking the relationships answer

**Files:**
- Modify: `artmind/linking/check.py`
- Test: `test/test_linking_check.py` (append)

- [ ] **Step 1: Write the failing test (append)**

```python
from artmind.linking.check import check_relationships

ENTS = [
    {"id": "m1", "name": "Mara Quill", "entity_class": "PERSON"},
    {"id": "m2", "name": "Tobin Vale", "entity_class": "PERSON"},
    {"id": "m3", "name": "Northwind Harbour", "entity_class": "PLACE"},
    {"id": "o1", "name": "harbour meeting", "entity_class": "EVENT"},
    {"id": "o2", "name": "storm", "entity_class": "EVENT"},
]


def test_relationships_checked_and_oriented():
    answer = {"relationships": [
        {"source": "m1", "target": "m2", "name": "knows", "derivation": "stated",
         "context": "Mara met Tobin Vale at Northwind Harbour last Monday."},
        {"source": "m3", "target": "m1", "name": "LIVES_IN", "derivation": "inferred"},
        {"source": "o1", "target": "o2", "name": "CAUSED_BY", "derivation": "stated", "context": "nowhere"},
        {"source": "m1", "target": "m3", "name": "OWNS"},
        {"source": "m1", "target": "m9", "name": "KNOWS"},
        {"source": "m1", "target": "m1", "name": "KNOWS"},
    ]}
    rels, drops = check_relationships([answer], TEXT, SCHEMA, ENTS, interpreted=False)
    got = {(r["source_name"], r["rel_type"], r["target_name"], r["role"], r["_derivation"]) for r in rels}
    assert got == {
        ("Mara Quill", "KNOWS", "Tobin Vale", None, "stated"),
        ("Mara Quill", "LIVES_IN", "Northwind Harbour", None, "inferred"),
        ("harbour meeting", "CAUSED_BY", "storm", "why", "inferred"),
    }
    assert drops.counts == {"downgraded": 1, "undeclared_relationship": 1, "unlinked_endpoint": 1, "self_loop": 1}


def test_relationships_ids_resolve_per_answer_prefix():
    ents = [{**e, "id": f"a1_{e['id']}"} for e in ENTS[:2]]
    answer = {"relationships": [{"source": "m1", "target": "m2", "name": "KNOWS"}]}
    rels, _ = check_relationships([answer], TEXT, SCHEMA, ents, interpreted=False)
    assert rels[0]["source_id"] == "a1_m1"
```

- [ ] **Step 2: Run to see it fail**

Run: `uv run --group dev pytest test/test_linking_check.py -q`
Expected: FAIL with `ImportError: cannot import name 'check_relationships'`.

- [ ] **Step 3: Implement (append to `check.py`)**

```python
def check_relationships(answers: list, chunk_text: str, schema: dict, entities: list[dict], *,
                        interpreted: bool = False) -> tuple[list[dict], Drops]:
    """`(relationships, drops)` from the relationships answers of one chunk. An id resolves to
    an entity of this chunk as given, or with any answer prefix (`a1_m1` for `m1`)."""
    drops = Drops()
    text_n = normalise(chunk_text)
    by_id: dict[str, dict] = {}
    for e in entities:
        by_id.setdefault(e["id"], e)
        bare = re.sub(r"^a\d+_", "", e["id"])
        by_id.setdefault(bare, e)
    rels: list[dict] = []
    seen: set[tuple] = set()
    for answer in answers:
        if not isinstance(answer, dict):
            drops.add("malformed", item="answer")
            continue
        for raw in _list(answer.get("relationships"), drops):
            a, b = by_id.get(str(raw.get("source") or "")), by_id.get(str(raw.get("target") or ""))
            if a is None or b is None:
                drops.add("unlinked_endpoint", item=f"{raw.get('source')}->{raw.get('target')}")
                continue
            if a["id"] == b["id"]:
                drops.add("self_loop", item=a["name"])
                continue
            name = str(raw.get("name") or "")
            direction = declared_direction(schema, a["entity_class"], b["entity_class"], name)
            if direction is None:
                drops.add("undeclared_relationship", item=f"{a['entity_class']}-{name}-{b['entity_class']}")
                continue
            if a["entity_class"] != b["entity_class"] and direction[0] != a["entity_class"]:
                a, b = b, a
            rel = re.sub(r"[^A-Za-z0-9_]", "_", name).upper()
            key = (a["id"], rel, b["id"])
            if key in seen:
                continue
            seen.add(key)
            role = relationship_role(schema, a["entity_class"], b["entity_class"], rel)
            derivation = _derivation(raw, text_n, interpreted, drops, f"{a['name']} {rel} {b['name']}")
            rels.append(_edge(a, b, rel, role, derivation, str(raw.get("context") or "")))
    return rels, drops
```

- [ ] **Step 4: Run the test**

Run: `uv run --group dev pytest test/test_linking_check.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add artmind/linking/check.py test/test_linking_check.py
git commit -m "feat(linking): code checks on the relationships answer"
```

---

### Task 7: Wiring linking into `extract_kg`

**Files:**
- Modify: `artmind/ingest.py` (`extract_kg`, its inner `_process_chunk`, `_build_observations`)
- Create: `test/test_linking_extract_kg.py`

Read first: `extract_kg` (`git grep -n "def extract_kg" artmind/ingest.py`), its vocabulary block (the comment "name vocabulary, retrieved ONCE"), `_process_chunk`'s `_step` helper and the entities / properties / relationships sections, the canonicalisation block ("per-document canonicalization: ONE call"), `_build_observations`, and how an existing extract_kg test drives the whole function with the LLM mocked (`git grep -ln "extract_kg(" test/ | head`; pick the closest, e.g. one that patches `_llm_extract` or `call_llm`). Follow that test's setup.

What changes, only when `extraction_mode(schema) == "linking"` and the domain is not chunks-only:

1. **Vocabulary:** load `artmind.vocabulary.model.load(domain)` once, where `retrieve_vocabulary` is called today; skip `retrieve_vocabulary`. A `VocabularyError` fails the file (raise; the message names the file). Keep `vocabulary = []` for the open path's prompt.
2. **Interpreted text:** compute once whether the document's text came through preprocess or page repair. Read the binary's `conversion.json` (find its reader: `git grep -n "conversion.json" artmind/ingest.py`) and treat the document as interpreted when its `preprocess` block reports changed text or `conversion.repaired` is non-empty. A note from the vault is never interpreted.
3. **Entities step:** instead of `build_entities_prompt`, build candidates (`linking.candidates.build(chunk_text, vocab, schema)`; log once per chunk when capped), then
   ```python
   answers, ok = _step(
       "entities",
       lambda text: linking_prompts.call1(text, schema, cands),
       lambda parts: [a for _, items in parts for a in (items if isinstance(items, list) else [items])],
   )
   ```
   `_step` returns whatever the parsed answer is (a dict here); normalise to a list (`answers if isinstance(answers, list) else [answers]`). Then `raw_entities, role_edges, drops = check_links(answers, chunk_text, schema, cands, anchor=anchor_date, stems=[registered_path.stem], interpreted=interpreted)`. Store `data["role_edges"] = role_edges` and `data["drops"] = drops.to_json()`. The rest of the entities section (`_filter_valid_items`, `_rewrite_entity_ids`, `data["entities"]`) runs unchanged on `raw_entities`. A step whose answers are all non-dicts is `failed` (loss guard).
4. **Relationships step:** instead of `build_relationships_prompt`, run `_step("relationships", lambda text: linking_prompts.call2(text, schema, data["raw_entities"]), <same merge>)`, then `rels, d2 = check_relationships(answers, chunk_text, schema, data["raw_entities"], interpreted=interpreted)`; `raw_rels = data.get("role_edges", []) + rels`; merge `d2` into `data["drops"]`. The rest of the section (`_rewrite_ref_ids`, EXTRACTED_FROM edges) runs unchanged. On resume, `role_edges` and `drops` come from the chunk JSON already on disk.
5. **Properties:** unchanged.
6. **Canonicalisation:** skip `canonicalize_document` (`canonical_names = {}`); keep the document-entity fold and `own_entities` exactly as today.
7. **Drops per document:** after the merge pass, sum every chunk's `drops` into one `Drops`; write it to `<llm_debug_dir>/drops.json` (create the dir; `llm_debug_dir` is already `_llm_debug_dir(doc_kg_dir)`, private); put `file_result["drops"] = dict(counts)`; log one line `Drops: <reason> <n>, ...` when non-empty. Nothing of this is written in open mode.
8. **`_build_observations`:** for an entity carrying `_when` (a dict from `When.to_json()`), when the class's own date property gave no date (`fact.valid_from` is None):
   - if `_when["valid_from"]`: use it as the fact's valid time (`valid_from`, `valid_to`, `precision`, `time_of_day`) with `valid_time_source` = `_when["source"]` (`phrase` or `model`);
   - else: `valid_precision="none"` (undated; never the document's precision), `valid_from=None`.
   Then copy these entity keys onto the observation when present: `_vocabulary_id`, `_scope`, `_derivation`, `_described`. Never copy `_when`, `_interpreted`, `_label_of`.

Tests (`test/test_linking_extract_kg.py`), driving `extract_kg` end to end with the LLM seam mocked and Neo4j mocked as the closest existing extract_kg test does; the schema is `_linking.SCHEMA` written into the test's schema dir; the vocabulary is `_linking.vocabulary()` saved with `artmind.vocabulary.model.save` into a monkeypatched `paths.DOMAIN_VOCABULARY_DIR`. The mock answers by prompt: a prompt containing `KNOWN ENTITIES` gets the call-1 answer, one containing `RELATIONSHIP NAMES` gets the call-2 answer, a properties prompt gets `[]`.

```python
def test_linking_document_stages_linked_entities_occasions_and_roles(linking_ingest):
    result = linking_ingest(
        "Mara met Tobin Vale at Northwind Harbour last Monday.",
        call1={"mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}, {"m": 2, "span": "Northwind Harbour", "link": "@Northwind Harbour"}],
               "occasions": [{"o": 1, "class": "EVENT", "what": "harbour meeting", "type": "meeting",
                              "when": "last Monday", "who": [{"ref": "m1", "rel": "PARTICIPATES_IN"}],
                              "where": [{"ref": "m2", "rel": "OCCURS_AT"}],
                              "context": "Mara met Tobin Vale at Northwind Harbour last Monday.", "derivation": "stated"}]},
        call2={"relationships": [{"source": "m1", "target": "m2", "name": "LIVES_IN", "derivation": "inferred"}]},
        document_date="2025-03-12",
    )
    obs = {o["name"]: o for o in result.observations}
    assert obs["Mara Quill"]["_vocabulary_id"] == "v-00000001"
    meeting = next(o for o in result.observations if o["entity_class"] == "EVENT")
    assert meeting["_derivation"] == "stated"
    assert meeting["_valid_from"] == "2025-03-10" and meeting["_valid_time_source"] == "phrase"
    rels = {(r["rel_type"], r.get("role"), r.get("_derivation")) for r in result.relationships if r["rel_type"] != "EXTRACTED_FROM"}
    assert rels == {("PARTICIPATES_IN", "who", "stated"), ("OCCURS_AT", "where", "stated"), ("LIVES_IN", None, "inferred")}
    assert result.calls == {"call1": 1, "call2": 1}  # no canonicalisation call, no entities prompt
    assert result.drops_file_exists is False  # nothing dropped


def test_drops_are_written_and_counted(linking_ingest):
    result = linking_ingest("Mara walked.", call1={"mentions": [{"m": 1, "span": "Zed", "link": "@Mara Quill"}]},
                            call2={"relationships": []})
    assert result.file_result["drops"] == {"span_missing": 1}
    assert result.drops_json["counts"] == {"span_missing": 1}


def test_undated_occasion_is_precision_none(linking_ingest):
    result = linking_ingest("We met at the harbour.", call1={"occasions": [
        {"o": 1, "class": "EVENT", "what": "harbour meeting", "type": "meeting",
         "context": "We met at the harbour.", "derivation": "stated"}]}, call2={"relationships": []},
        document_date="2025-03-12")
    meeting = next(o for o in result.observations if o["entity_class"] == "EVENT")
    assert meeting["_valid_precision"] == "none"


def test_open_schema_is_unchanged(open_ingest_prompts):
    # The same document under a schema without `extraction:` sends exactly today's prompts.
    assert open_ingest_prompts.before == open_ingest_prompts.after
```

Call-1 answers in these tests name a candidate as `"@<entry name>"`; the fixture maps each to its
`C<n>` by reading the `C<n> <CLASS> <name>` lines of the call-1 prompt it receives (numbers depend on
match length). Build the `linking_ingest` fixture in the test file: it writes the note and schema, saves the vocabulary, patches the LLM seam (record prompts, count calls by kind), runs `extract_kg` (and only the staging part; no graph commit needed if the closest existing test stops there), and returns a small object with `observations` and `relationships` read from the staged `observations.json` / `relationships.json`, `file_result`, `calls`, `drops_json` and `drops_file_exists`. `open_ingest_prompts` runs the same note with `extraction:` removed from the schema, once on this branch's code and compares to a stored expected prompt list captured **before** this task's code change (capture it in Step 2 below and commit it as a fixture string in the test).

- [ ] **Step 1: Write the tests above, plus the fixtures**
- [ ] **Step 2: Capture today's open-mode prompts** for the `open_ingest_prompts` test by running the fixture on the code before your change; paste them into the test as the expected value.
- [ ] **Step 3: Run to see the linking tests fail**

Run: `uv run --group dev pytest test/test_linking_extract_kg.py -q`
Expected: the three linking tests FAIL (no linking path), the open test PASSES.

- [ ] **Step 4: Implement steps 1-8 above in `artmind/ingest.py`**

Import at the top of `extract_kg`'s linking branch only (`from artmind.linking import candidates as linking_candidates, prompts as linking_prompts`; `from artmind.linking.check import Drops, check_links, check_relationships`), so the open path imports nothing new.

- [ ] **Step 5: Run the new tests and the ingest suite**

Run: `uv run --group dev pytest test/test_linking_extract_kg.py test/test_ingest*.py test/test_extract*.py -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add artmind/ingest.py test/test_linking_extract_kg.py
git commit -m "feat(linking): extract_kg runs the linking and relationships calls when the schema opts in"
```

---

### Task 8: Drops on the job row and in `job-status`

**Files:**
- Modify: `artmind/db.py`, `artmind/jobs.py`, `artmind/worker.py` (wherever `failed_chunks` travels from `file_result` to `jobs.update_file_status`)
- Test: the existing jobs/job-status tests (`git grep -ln "failed_chunks" test/`), extended

Follow `failed_chunks` exactly: `git grep -n "failed_chunks" artmind/` shows the column migration in `db.py`, the `update_file_status(..., failed_chunks=)` parameter in `jobs.py`, the select list and the payload key in `job-status`, and the worker call that passes `file_result["failed_chunks"]`.

- [ ] **Step 1: Write the failing test** next to the existing `failed_chunks` test: a file row updated with `drops={"span_missing": 2}` shows `"drops": {"span_missing": 2}` in the job-status file entry; a row without drops shows no `drops` key (or `{}` — match how `failed_chunks` absence is shown).
- [ ] **Step 2: Run to see it fail.**
- [ ] **Step 3: Implement:** `ALTER TABLE ingestion_job_files ADD COLUMN drops TEXT` (guarded like `failed_chunks`); `update_file_status(..., drops: dict | None = None)` storing `json.dumps(drops)`; the job-status reader adds the key; the worker passes `file_result.get("drops")`.
- [ ] **Step 4: Run** the jobs/job-status/worker tests: `uv run --group dev pytest test/test_jobs*.py test/test_worker*.py test/test_job_status*.py -q` (use the files that exist).
- [ ] **Step 5: Regenerate the Obsidian plugin fixtures if `test/test_plugin_fixtures.py` fails** (`ARTMIND_REGEN_PLUGIN_FIXTURES=1 uv run --group dev pytest test/test_plugin_fixtures.py -q`), then `just obsidian-plugin-test`.
- [ ] **Step 6: Commit**

```bash
git add artmind/db.py artmind/jobs.py artmind/worker.py test/
git commit -m "feat(linking): extraction drop counts on the job row and in job-status"
```

---

### Task 9: Role and derivation on `RELATES_TO`

**Files:**
- Modify: `artmind/projection.py` (`_relation_groups`, `_relation_groups_batch`, `_group_relations`, `_write_relates_to_batch`, and the single-entity writer `_sync_relates_to`)
- Create: `test/test_linking_projection.py`

`ASSERTS_RELATION` already receives `role`, `_derivation` and `context` from a staged relationship: `_write_relation_observations` flattens every non-structural key onto the edge. Check that with a test before changing the projection.

- [ ] **Step 1: Write the failing tests**

```python
from artmind.projection import _group_relations


def test_group_relations_merges_role_and_derivation():
    rows = [
        {"rel_type": "PARTICIPATES_IN", "other_key": "k1", "doc_id": "d1", "chunk_id": "c1", "role": "who", "derivation": "inferred"},
        {"rel_type": "PARTICIPATES_IN", "other_key": "k1", "doc_id": "d2", "chunk_id": "c2", "role": "who", "derivation": "stated"},
        {"rel_type": "KNOWS", "other_key": "k2", "doc_id": "d1", "chunk_id": "c1"},
    ]
    g = _group_relations(rows)
    p = g[("PARTICIPATES_IN", "k1")]
    assert (p["role"], p["_derivation"], p["stated_count"], p["inferred_count"]) == ("who", "stated", 1, 1)
    k = g[("KNOWS", "k2")]
    assert k["role"] is None and k["_derivation"] is None and k["stated_count"] == 0


def test_inferred_only_and_interpreted():
    g = _group_relations([{"rel_type": "X", "other_key": "k", "derivation": "inferred"}])
    assert g[("X", "k")]["_derivation"] == "inferred"
    g = _group_relations([{"rel_type": "X", "other_key": "k", "derivation": "interpreted"},
                          {"rel_type": "X", "other_key": "k", "derivation": "inferred"}])
    assert g[("X", "k")]["_derivation"] == "interpreted"
```

Plus a recorder test (pattern: `test/_neo4j_recorder.py`, `test/test_update.py`'s `run_side_effect`) asserting that:
- the `_relation_groups_batch` Cypher returns `r.role AS role, r._derivation AS derivation`;
- `_write_relates_to_batch` sends rows carrying `role`, `_derivation`, `stated_count`, `inferred_count`, and its Cypher sets them on `r`;
- `_write_relation_observations` (ingest) sends `role` and `_derivation` in `props` for a staged relationship that carries them.

- [ ] **Step 2: Run to see them fail**

Run: `uv run --group dev pytest test/test_linking_projection.py -q`

- [ ] **Step 3: Implement**

In every `ASSERTS_RELATION` read in `projection.py` (single and batch, outgoing and incoming) add `r.role AS role, r._derivation AS derivation` to the `RETURN`. In `_group_relations`:

```python
        g = groups.setdefault((rel_type, other_key), {
            "chunk_ids": [], "doc_ids": [], "observation_count": 0,
            "role": None, "stated_count": 0, "inferred_count": 0, "interpreted_count": 0,
        })
        ...
        if row.get("role") and not g["role"]:
            g["role"] = row["role"]
        d = row.get("derivation")
        if d in ("stated", "inferred", "interpreted"):
            g[f"{d}_count"] += 1
    for g in groups.values():
        g["_derivation"] = ("stated" if g["stated_count"] else "interpreted" if g["interpreted_count"]
                            else "inferred" if g["inferred_count"] else None)
    return groups
```

Where the rows for `_write_relates_to_batch` / `_sync_relates_to` are built from a group, pass `role`, `_derivation`, `stated_count`, `inferred_count` through; in the Cypher, `SET r.role = row.role, r._derivation = row._derivation, r.stated_count = row.stated_count, r.inferred_count = row.inferred_count` (Neo4j drops a null property on SET, which is what an open-mode edge should get). Keep `interpreted_count` out of the graph (it only decides the merged value); say so in the docstring.

- [ ] **Step 4: Run the new tests and the projection suite**

Run: `uv run --group dev pytest test/test_linking_projection.py test/test_projection*.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add artmind/projection.py test/test_linking_projection.py
git commit -m "feat(linking): RELATES_TO carries role and a merged derivation"
```

---

### Task 10: Delete the experiment

**Files:**
- Delete: `artmind/experiments/` (`__init__.py`, `closed_task.py`), `docs/kg-extraction-study/scripts/initial_forms_check.py`, `docs/kg-extraction-study/scripts/e6_replay.py`
- Modify: `artmind/ingest.py` (the three `closed_task` hooks), `docs/kg-extraction-study/scripts/README.md` (remove the two rows; add a line: "closed_task's linking logic moved into `artmind/linking/` (P4a); `c2_lib.py` keeps its own copy for the note 17 replay")

- [ ] **Step 1:** `git grep -n "experiments\|closed_task\|_closed\." -- artmind test` and list every hit.
- [ ] **Step 2:** Remove each hook so the code reads as if the experiment never existed: the vocabulary block's `_closed.enabled()` condition (keep `chunks_only`), the entities step's closed branch and `closed_rels`, the canonicalisation block's `_closed.enabled()` condition (keep `chunks_only`).
- [ ] **Step 3:** Delete the files listed above.
- [ ] **Step 4:** `git grep -n "closed_task\|artmind.experiments" -- artmind test docs/kg-extraction-study/scripts` must print only `c2_lib.py`'s comment (it imports `closed_task_copy`).
- [ ] **Step 5:** Run `uv run --group dev pytest test/test_ingest*.py test/test_linking*.py -q`. Expected: PASS.
- [ ] **Step 6: Commit**

```bash
git add -A artmind/experiments artmind/ingest.py docs/kg-extraction-study/scripts
git commit -m "chore: remove the kg-extraction study's closed-task experiment"
```

---

### Task 11: Docs and the full suite

**Files:**
- Modify: `CLAUDE.md`, `docs/superpowers/plans/2026-12-11-schema-led-extraction-roadmap.md`, `artmind/skills/artmind-create-schema/` (the reference that lists schema top-level keys; `git grep -ln "graph_extraction" artmind/skills/artmind-create-schema`)

- [ ] **Step 1: CLAUDE.md.** Add one row for `artmind/linking/` in the Repo layout table, house style (dense paragraph, spec and plan paths): `extraction: linking` opt-in (`schema_validate.extraction_mode`); candidates (vocabulary entries of `name` classes whose forms occur in the chunk, narrator first, cap 60); call 1 (mentions linked `C<n>`, proposed and described names document-scoped, labels, occasions with who/where/about/why role edges) and call 2 (relationships over validated ids) as the `entities` / `relationships` steps; code checks and reasons; drops in `logs/extraction-debug/<domain>/<folder>/drops.json`, `file_result["drops"]`, job row and `job-status`; `_derivation` (stated needs its context sentence in the chunk; `interpreted` after preprocess or page repair) on relationships and occasion observations, merged on `RELATES_TO` with `role`, `stated_count`, `inferred_count`; occasion dates by code first (`linking.dates`, `temporal.relative_words` override), `_valid_time_source: phrase | model`, undated occasions precision `none`; observations carry `_vocabulary_id`, `_scope`, `_described`; no canonicalisation call in linking mode until P4b; chunk text goes to the provider as before. Remove the experiment from wherever CLAUDE.md mentions it (`git grep -n "closed" CLAUDE.md`).
- [ ] **Step 2: Roadmap.** Replace the P4 row with P4a (this plan, written) and P4b ("Document identity and vocabulary upkeep": document-scoped candidates across chunks, C3 variant folding + narrowed canonicalisation with described-person same-as, rekey after review decisions, promotion, pending names in `ingest sync`/`job-status`, retire `retrieve_vocabulary`/`named_classes`, dotted-child vocabulary, alias-equals-name check, narrow `propose`'s except, occasion `:Entity` `_derivation` merge). Add a "Carried forward from P4a" section with anything the reviews of this plan left open.
- [ ] **Step 3: create-schema skill.** Document `extraction: open | linking` beside `graph_extraction`, one short paragraph: what linking needs from a schema (identity on every class, roles on occasion relationships, closed `types:` on occasion and category classes, a populated domain vocabulary from `artmind vocabulary propose`), and that P8 makes it the default.
- [ ] **Step 4: Full suite.** `uv run --group dev pytest test/ -q`. Expected: all pass.
- [ ] **Step 5: Commit**

```bash
git add CLAUDE.md docs/superpowers/plans/2026-12-11-schema-led-extraction-roadmap.md artmind/skills/artmind-create-schema
git commit -m "docs(linking): CLAUDE.md, create-schema skill and roadmap"
```

---

## Self-review notes

- Spec §6.3 item 3 (document-scoped candidates), §6.7 and the C1c/§10.3 staging work are explicitly P4b; §6.5 is P5.
- `when` (§8.1): absolute → `parse_valid`; relative patterns → code; else model (`model`); else undated. Chaining "two days after the interview" is not built: such a phrase falls to the model's value, marked `model`. Add to P4b's carry-forward if a reviewer wants it.
- The `stated` check is implemented as "the item's context sentence occurs in the chunk": deterministic and stricter than a content-word overlap; spec §6.8 names the intent, this is the rule.
- Category labels: §6.4 says labels attach to a subject. Call 1 records `of` (`_label_of`, not staged); the subject edge itself comes from call 2 (the schema's declared relationship, e.g. PERSON FEELS EMOTION). If a reviewer wants call 1's `of` turned into an edge, it needs a declared relationship name per category class: carry forward.
- Types used across tasks: `Candidate` (Task 2) fields used in Tasks 4-5; `When.to_json()` (Task 3) read in Task 7 as `_when["valid_from"|"valid_to"|"precision"|"time_of_day"|"source"]`; `Drops.to_json/from_json` (Task 5) used in Task 7; entity keys `_vocabulary_id`, `_scope`, `_described`, `_derivation`, `_when`, `_interpreted`, `_label_of` (Task 5) handled in Task 7.
