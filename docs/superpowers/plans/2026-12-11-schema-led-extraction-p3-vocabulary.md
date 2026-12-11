# Schema-led extraction P3: domain vocabulary — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give every domain a committed, reviewed list of the named things it knows (`domains/vocabulary/<domain>.yaml`), built by a proposal pass over the domain's documents and changed only by explicit review commands.

**Architecture:** A new package `artmind/vocabulary/` with four focused modules: `forms` (pure text normalisation and form rules), `model` (the file format, validation, atomic save), `review` (pure accept / reject / rename / merge / split), `propose` (pure: turn model answers into groups and admit them) and `sources` (I/O: the domain's documents, windows, prompt, answer cache, the LLM call). A `vocabulary` CLI group wraps them as tier-1 writes with `--dryRun` and an `effect` block. The narrator is read from the vocabulary first, the plan config second.

**Tech Stack:** Python 3.14, Click (rich-click), PyYAML, pytest with `CliRunner`. No Neo4j. LLM only in `vocabulary propose`, stubbed in every test.

**Spec:** `docs/superpowers/specs/2026-12-10-extraction-redesign-design.md` §10 (contract, proposal, review, surfaces), §6.3 (what the candidate list will read), §14.1 C1 and C11. Roadmap: `docs/superpowers/plans/2026-12-11-schema-led-extraction-roadmap.md` (P3 row and the P1 carry-forward note).

---

## Scope

In this plan:

- The file format and its reader/writer: entries with `id`, `name`, `class`, `status` (`accepted | pending | rejected`), `aliases`, `proposed_aliases`, `documents`, `source` (`proposal | user | graph`), optional `disambiguator`, `narrator`, `merged_ids`, `split_from`.
- `artmind vocabulary propose | list | show | accept | merge | rename | split | reject`. Every write is tier 1.
- Admission rules (§10.2): span check, filename forms dropped, pronouns dropped, a name seen in ≥ 2 documents becomes `pending`, a class declared `admit: always` admits on one document, a name matching a rejected entry is not proposed again.
- Kin words (C11): the shipped kin list (`artmind/insights/aliases.yaml`) never groups two names and never becomes an alias by itself. A kin form found beside a name is put in that entry's `proposed_aliases`; review moves it to `aliases`.
- The narrator: one entry may carry `narrator: true` (set by `vocabulary accept --narrator`); `domain_config.narrator(domain)` returns it before falling back to `domains/plan/<domain>.yaml`.

Moved to later plans, because what they act on does not exist yet (Task 7 writes these into the roadmap):

- **P4:** promotion of document-scoped names and rekeying staged observations after a review decision. Staged observations carry no vocabulary entry id until P4's linking call writes one; review here records `merged_ids` and `split_from` so P4 can rekey deterministically. P4 also decides whether a dotted child domain reads its own file or its family's, and makes `ingest sync` / `job-status` report pending names.
- **P6:** preprocess `name_corrections`, `insights/aliases.yaml` readers and the mart's kinship lookup switching to the vocabulary's aliases.
- **P9 (or its own plan):** the Curate → Vocabulary pane and the Obsidian plugin notice.

Categories and occasions are not proposed: their labels and types are declared in the schema (§10.1). The vocabulary holds classes whose identity is `name`.

## File structure

| File | Responsibility |
|---|---|
| Create `artmind/vocabulary/__init__.py` | Package docstring only. |
| Create `artmind/vocabulary/forms.py` | `normalise`, `occurs`, `is_filename_form`, `initial_form`, `kin_words`, `PRONOUNS`, `TITLES`. Pure. |
| Create `artmind/vocabulary/model.py` | `Entry`, `Vocabulary`, `VocabularyError`, `vocabulary_file`, `load`, `save`, `check`, `classes`. |
| Create `artmind/vocabulary/review.py` | `accept`, `reject`, `rename`, `merge`, `split`. Pure: return a new `Vocabulary` and a one-line description. |
| Create `artmind/vocabulary/propose.py` | `Document`, `Candidate`, `Group`, `candidates_from_answer`, `group`, `admit`, `ProposalResult`. Pure. |
| Create `artmind/vocabulary/sources.py` | `documents`, `Window`, `windows`, `prompt`, `cache_key`, `ask`, `window_chars`. I/O. |
| Modify `artmind/vault.py` | `VaultLayout.vocabulary_dir`. |
| Modify `paths.py` | `DOMAIN_VOCABULARY_DIR`. |
| Modify `artmind/domain_config.py` | `narrator()` reads the vocabulary first. |
| Modify `artmind/cli_conventions.py` | `EFFECT_KINDS` gains `vocabulary_entry`, `vocabulary_proposal`; `WRITE_COMMANDS` gains the six writes at tier 1. |
| Modify `artmind/cli.py` | The `vocabulary` group and its eight commands; `COMMAND_GROUPS`. |
| Create `test/_vocabulary_cli.py` | Shared fixture (`voc_home`) and `run` helper. |
| Create `test/test_vocabulary_forms.py`, `test_vocabulary_model.py`, `test_vocabulary_review.py`, `test_vocabulary_propose.py`, `test_vocabulary_sources.py`, `test_vocabulary_cli.py`, `test_domain_config_narrator_vocabulary.py` | Unit and CLI tests. |
| Create `test/test_dry_run_vocabulary_{propose,accept,reject,rename,merge,split}.py` | Tier-1 dry-run tests the contract test requires. |
| Modify `CLAUDE.md`, `artmind/skills/artmind-curate/SKILL.md`, the roadmap | Docs. |

All test data is invented (names like "Mara Quill", "Tobin Vale", "Northwind Mills"). No corpus text.

---

### Task 1: Forms and the file model

**Files:**
- Create: `artmind/vocabulary/__init__.py`, `artmind/vocabulary/forms.py`, `artmind/vocabulary/model.py`
- Modify: `artmind/vault.py` (after the `plan_dir` property), `paths.py` (after `DOMAIN_PLAN_DIR`)
- Test: `test/test_vocabulary_forms.py`, `test/test_vocabulary_model.py`

- [ ] **Step 1: Write the failing tests**

`test/test_vocabulary_forms.py`:

```python
from artmind.vocabulary import forms


def test_normalise_folds_case_possessive_punctuation_and_underscores():
    assert forms.normalise("  Mara   Quill's ") == "mara quill"
    assert forms.normalise("Northwind-Mills, Ltd.") == "northwind-mills ltd"
    assert forms.normalise("policy_aml") == "policy aml"
    assert forms.normalise("Ｍara") == "mara"          # NFKC
    assert forms.normalise(None) == ""


def test_occurs_matches_whole_words_only():
    text = forms.normalise("We met Mara Quill at Northwind Mills.")
    assert forms.occurs("mara quill", text)
    assert forms.occurs("northwind mills", text)
    assert not forms.occurs("mara q", text)
    assert not forms.occurs("mill", text)


def test_filename_forms():
    stems = ["policy_aml", "2024-03-01 board minutes"]
    assert forms.is_filename_form("policy_aml", stems)
    assert forms.is_filename_form("Policy AML", stems)          # equals a stem once normalised
    assert forms.is_filename_form("risk_register", stems)        # underscore = file-name shape
    assert not forms.is_filename_form("Anti-Money Laundering Policy", stems)


def test_initial_form():
    assert forms.initial_form("Mara Quill") == "mara q"
    assert forms.initial_form("Dr Mara Quill") is None          # title first
    assert forms.initial_form("mara quill") is None             # not written capitalised
    assert forms.initial_form("Mara") is None
    assert forms.initial_form("Mara Q") is None                 # already an initial


def test_kin_words_come_from_the_shipped_list():
    words = forms.kin_words()
    assert {"dad", "mum", "mother"} <= words
    assert "mara" not in words
```

`test/test_vocabulary_model.py`:

```python
import pytest
import yaml

import paths
from artmind.vocabulary import model
from artmind.vocabulary.model import Entry, Vocabulary, VocabularyError


@pytest.fixture
def voc_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "DOMAIN_VOCABULARY_DIR", tmp_path / "vocabulary")
    return tmp_path / "vocabulary"


def test_missing_file_is_an_empty_vocabulary(voc_dir):
    v = model.load("journal")
    assert v.domain == "journal" and v.entries == []


def test_round_trip_keeps_order_and_omits_empty_optionals(voc_dir):
    v = Vocabulary("journal", [])
    e = Entry(id=v.new_id("PERSON", "Mara Quill"), name="Mara Quill", entity_class="PERSON",
              aliases=["Mara"], documents=3)
    v.entries.append(e)
    model.save(v)
    raw = yaml.safe_load((voc_dir / "journal.yaml").read_text())
    assert raw["format"] == model.FORMAT and raw["domain"] == "journal"
    assert raw["entries"] == [{"id": e.id, "name": "Mara Quill", "class": "PERSON", "status": "pending",
                               "aliases": ["Mara"], "documents": 3, "source": "proposal"}]
    again = model.load("journal")
    assert again.entries == [e]


def test_ids_are_stable_and_never_collide():
    v = Vocabulary("journal", [])
    a = v.new_id("PERSON", "Mara Quill")
    assert a == Vocabulary("x", []).new_id("PERSON", "mara  quill") and a.startswith("v-")
    v.entries.append(Entry(id=a, name="Mara Quill", entity_class="PERSON"))
    b = v.new_id("PERSON", "Mara Quill")
    assert b != a


def test_forms_and_lookup():
    e = Entry(id="v-1", name="Mara Quill", entity_class="PERSON", aliases=["Mara", "M. Quill"])
    assert e.forms() == {"mara quill", "mara", "m quill"}
    v = Vocabulary("journal", [e])
    assert v.by_form("PERSON", "mara") == [e] and v.by_form("ORGANIZATION", "mara") == []
    assert v.get("v-1") is e
    with pytest.raises(VocabularyError, match="no entry v-9"):
        v.get("v-9")


@pytest.mark.parametrize("entries, message", [
    ([{"id": "v-1", "name": "A", "class": "PERSON", "status": "maybe"}], "status"),
    ([{"id": "v-1", "name": "A", "class": "PERSON"}, {"id": "v-1", "name": "B", "class": "PERSON"}], "duplicate id"),
    ([{"id": "v-1", "name": "", "class": "PERSON"}], "name"),
    ([{"id": "v-1", "name": "A", "class": "PERSON", "narrator": True},
      {"id": "v-2", "name": "B", "class": "PERSON", "narrator": True}], "one narrator"),
    ([{"id": "v-1", "name": "A", "class": "PERSON"}, {"id": "v-2", "name": "a", "class": "PERSON"}],
     "same name"),
])
def test_invalid_files_are_refused(voc_dir, entries, message):
    voc_dir.mkdir()
    (voc_dir / "journal.yaml").write_text(yaml.safe_dump({"format": 1, "domain": "journal", "entries": entries}))
    with pytest.raises(VocabularyError, match=message):
        model.load("journal")


def test_same_name_is_allowed_with_different_disambiguators(voc_dir):
    voc_dir.mkdir()
    (voc_dir / "journal.yaml").write_text(yaml.safe_dump({"format": 1, "domain": "journal", "entries": [
        {"id": "v-1", "name": "Sam Reed", "class": "PERSON", "disambiguator": "neighbour"},
        {"id": "v-2", "name": "Sam Reed", "class": "PERSON", "disambiguator": "colleague"}]}))
    assert len(model.load("journal").entries) == 2


def test_bad_domain_name_is_refused():
    with pytest.raises(VocabularyError, match="domain"):
        model.vocabulary_file("../etc")


def test_classes_are_the_name_identity_classes():
    schema = {"entity_types": {
        "PERSON": {"identity": "name"}, "EMOTION": {"identity": "category"},
        "MEETING": {"identity": "occasion"}, "CLAUSE": {"identity": "part"}, "ORGANIZATION": {}}}
    assert model.classes(schema) == ["ORGANIZATION", "PERSON"]
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --group dev pytest test/test_vocabulary_forms.py test/test_vocabulary_model.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'artmind.vocabulary'`.

- [ ] **Step 3: Add the run-folder path**

In `artmind/vault.py`, after the `plan_dir` property:

```python
    @property
    def vocabulary_dir(self) -> Path:
        """Domain vocabularies (spec 2026-12-10 §10.1): one `<domain>.yaml` each."""
        return self.domains_dir / "vocabulary"
```

In `paths.py`, after the `DOMAIN_PLAN_DIR = _RUN.plan_dir` line:

```python
# Domain vocabularies (spec 2026-12-10 §10.1): one <domain>.yaml per domain, the reviewed list
# of named things a domain knows. User data like views -- never seeded -- and outside schemas/
# so a review decision never changes projection.schema_set_hash().
DOMAIN_VOCABULARY_DIR = _RUN.vocabulary_dir
```

- [ ] **Step 4: Write `forms.py`**

`artmind/vocabulary/__init__.py`:

```python
"""The domain vocabulary (spec 2026-12-10 §10): the reviewed list of named things a domain knows."""
```

`artmind/vocabulary/forms.py`:

```python
"""Text rules for vocabulary names: one normaliser, whole-word matching, and the forms the
proposal drops. Pure; English defaults (titles, pronouns) live here and nowhere else."""
from __future__ import annotations

import re
import unicodedata
from functools import cache
from importlib import resources

import yaml

_POSSESSIVE = re.compile(r"[’']s\b")
_NOT_WORD = re.compile(r"[^\w\s&-]|_")

#: Words that never stand for a named thing on their own.
PRONOUNS = frozenset({"i", "me", "my", "we", "us", "our", "you", "your", "he", "him", "his", "she", "her",
                      "they", "them", "their", "it", "its"})
#: Words that may open a name but are not a first name (English default).
TITLES = frozenset({"the", "a", "an", "my", "our", "dr", "mr", "mrs", "ms", "mx", "prof", "sir", "dame"})


def normalise(text) -> str:
    """Case-folded, NFKC, possessive `'s` dropped, punctuation (but `&` and `-`) and `_` to
    spaces, whitespace collapsed. The one comparison form for vocabulary names."""
    s = unicodedata.normalize("NFKC", str(text or ""))
    s = _POSSESSIVE.sub("", s)
    s = _NOT_WORD.sub(" ", s)
    return " ".join(s.split()).casefold()


def occurs(form: str, normalised_text: str) -> bool:
    """Whether the normalised `form` occurs in `normalised_text` as whole words."""
    return bool(form) and f" {form} " in f" {normalised_text} "


def is_filename_form(raw: str, stems) -> bool:
    """A name shaped like a file name: it contains `_`, or it equals one of the documents'
    file stems once normalised (`policy_aml`, `Policy AML` for a file `policy_aml.md`)."""
    if "_" in str(raw):
        return True
    n = normalise(raw)
    return bool(n) and n in {normalise(s) for s in stems}


def initial_form(raw: str) -> str | None:
    """`Mara Quill` -> `mara q`: first word + the last word's initial, when every word is
    written capitalised, the first is not a title and the last is not already an initial."""
    words = re.sub(r"[^\w\s]", " ", str(raw or "")).split()
    if len(words) < 2 or not all(w[:1].isupper() for w in words):
        return None
    first, last = words[0].casefold(), words[-1].casefold()
    if first in TITLES or len(last) < 2 or not (first.isalpha() and last.isalpha()):
        return None
    return f"{first} {last[0]}"


@cache
def kin_words() -> frozenset[str]:
    """Generic kin words (`dad`, `mum`, ...) from the shipped list (spec §10.1, C11). They are
    language, not this vault's facts: they only ever propose aliases."""
    groups = yaml.safe_load(resources.files("artmind.insights").joinpath("aliases.yaml").read_text()) or []
    return frozenset(normalise(w) for g in groups for w in g if normalise(w))
```

- [ ] **Step 5: Write `model.py`**

```python
"""The domain vocabulary file (spec 2026-12-10 §10.1): `<ARTMIND_HOME>/domains/vocabulary/<domain>.yaml`.

User data, committed with the vault, never seeded. Written only by the `artmind vocabulary`
commands, atomically. Links (P4) will store entry ids, so ids never change once given.
"""
from __future__ import annotations

import hashlib
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import yaml

import paths
from artmind.vocabulary.forms import normalise

FORMAT = 1
STATUSES = ("accepted", "pending", "rejected")
SOURCES = ("proposal", "user", "graph")
_KEYS = ("id", "name", "class", "status", "aliases", "proposed_aliases", "documents", "source",
         "disambiguator", "narrator", "merged_ids", "split_from")


class VocabularyError(ValueError):
    """A vocabulary file cannot be read, breaks the format, or a review action is refused."""


@dataclass
class Entry:
    id: str
    name: str
    entity_class: str
    status: str = "pending"
    aliases: list[str] = field(default_factory=list)
    proposed_aliases: list[str] = field(default_factory=list)
    documents: int = 0
    source: str = "proposal"
    disambiguator: str = ""
    narrator: bool = False
    merged_ids: list[str] = field(default_factory=list)
    split_from: str = ""

    def forms(self) -> set[str]:
        """Normalised name and aliases: what a mention may match."""
        return {f for f in (normalise(x) for x in [self.name, *self.aliases]) if f}

    def to_yaml(self) -> dict:
        out = {"id": self.id, "name": self.name, "class": self.entity_class, "status": self.status}
        for key in ("aliases", "proposed_aliases"):
            if getattr(self, key):
                out[key] = list(getattr(self, key))
        out["documents"] = self.documents
        out["source"] = self.source
        if self.disambiguator:
            out["disambiguator"] = self.disambiguator
        if self.narrator:
            out["narrator"] = True
        if self.merged_ids:
            out["merged_ids"] = list(self.merged_ids)
        if self.split_from:
            out["split_from"] = self.split_from
        return out

    def to_json(self) -> dict:
        return self.to_yaml()


@dataclass
class Vocabulary:
    domain: str
    entries: list[Entry]

    def get(self, entry_id: str) -> Entry:
        for e in self.entries:
            if e.id == entry_id:
                return e
        raise VocabularyError(f"{self.domain}: no entry {entry_id}")

    def by_form(self, entity_class: str, form: str) -> list[Entry]:
        return [e for e in self.entries if e.entity_class == entity_class and form in e.forms()]

    def narrator(self) -> Entry | None:
        return next((e for e in self.entries if e.narrator), None)

    def new_id(self, entity_class: str, name: str) -> str:
        """`v-` + 8 hex of class and normalised name; a later salt when that id is taken."""
        taken = {e.id for e in self.entries}
        salt = 0
        while True:
            seed = f"{entity_class}|{normalise(name)}" + (f"|{salt}" if salt else "")
            candidate = "v-" + hashlib.sha256(seed.encode()).hexdigest()[:8]
            if candidate not in taken:
                return candidate
            salt += 1

    def copy(self) -> "Vocabulary":
        return Vocabulary(self.domain, [Entry(**{k: (list(v) if isinstance(v, list) else v)
                                                 for k, v in e.__dict__.items()}) for e in self.entries])


def vocabulary_file(domain: str) -> Path:
    from artmind.domain_config import is_domain_name

    if not is_domain_name(domain):
        raise VocabularyError(f"{domain!r} is not a domain name")
    return Path(paths.DOMAIN_VOCABULARY_DIR) / f"{domain}.yaml"


def classes(schema: dict) -> list[str]:
    """The classes the vocabulary holds: identity `name` (categories and occasion types are
    declared in the schema, parts are found by structure)."""
    from artmind.schema_validate import class_identity

    types = schema.get("entity_types") if isinstance(schema, dict) else None
    return sorted(c for c in (types if isinstance(types, dict) else {}) if class_identity(schema, c) == "name")


def _entry(raw, source: str) -> Entry:
    if not isinstance(raw, dict) or not set(raw) <= set(_KEYS):
        raise VocabularyError(f"{source}: an entry must be a map with keys from {', '.join(_KEYS)}")
    for key in ("id", "name", "class"):
        if not isinstance(raw.get(key), str) or not raw[key].strip():
            raise VocabularyError(f"{source}: entry {raw.get('id')!r} needs a non-empty {key}")
    status, src = raw.get("status", "pending"), raw.get("source", "proposal")
    if status not in STATUSES:
        raise VocabularyError(f"{source}: entry {raw['id']}: status must be one of {', '.join(STATUSES)}")
    if src not in SOURCES:
        raise VocabularyError(f"{source}: entry {raw['id']}: source must be one of {', '.join(SOURCES)}")
    for key in ("aliases", "proposed_aliases", "merged_ids"):
        value = raw.get(key, [])
        if not isinstance(value, list) or not all(isinstance(x, str) and x.strip() for x in value):
            raise VocabularyError(f"{source}: entry {raw['id']}: {key} must be a list of strings")
    if not isinstance(raw.get("documents", 0), int) or raw.get("documents", 0) < 0:
        raise VocabularyError(f"{source}: entry {raw['id']}: documents must be a count")
    return Entry(id=raw["id"].strip(), name=raw["name"].strip(), entity_class=raw["class"].strip(),
                 status=status, aliases=list(raw.get("aliases", [])),
                 proposed_aliases=list(raw.get("proposed_aliases", [])), documents=raw.get("documents", 0),
                 source=src, disambiguator=str(raw.get("disambiguator") or ""),
                 narrator=raw.get("narrator") is True, merged_ids=list(raw.get("merged_ids", [])),
                 split_from=str(raw.get("split_from") or ""))


def check(vocab: Vocabulary, source: str = "") -> None:
    """Refuse duplicate ids, more than one narrator, and two entries of one class with the same
    normalised name unless their disambiguators differ."""
    source = source or vocab.domain
    ids, names = set(), set()
    for e in vocab.entries:
        if e.id in ids:
            raise VocabularyError(f"{source}: duplicate id {e.id}")
        ids.add(e.id)
        key = (e.entity_class, normalise(e.name), normalise(e.disambiguator))
        if key in names:
            raise VocabularyError(f"{source}: two {e.entity_class} entries have the same name {e.name!r}; "
                                  "give them different disambiguators")
        names.add(key)
    if sum(e.narrator for e in vocab.entries) > 1:
        raise VocabularyError(f"{source}: only one narrator is allowed")


def load(domain: str) -> Vocabulary:
    path = vocabulary_file(domain)
    if not path.is_file():
        return Vocabulary(domain, [])
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise VocabularyError(f"{path}: cannot be read -- {exc}") from exc
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("entries", []), list):
        raise VocabularyError(f"{path}: expected format {FORMAT} with an entries list")
    vocab = Vocabulary(domain, [_entry(raw, str(path)) for raw in data.get("entries") or []])
    check(vocab, str(path))
    return vocab


def save(vocab: Vocabulary) -> Path:
    check(vocab)
    path = vocabulary_file(vocab.domain)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {"format": FORMAT, "domain": vocab.domain, "entries": [e.to_yaml() for e in vocab.entries]}
    fd, tmp = tempfile.mkstemp(prefix=f".{path.stem}-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(yaml.safe_dump(body, sort_keys=False, allow_unicode=True))
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return path
```

- [ ] **Step 6: Run the tests to verify they pass**

Run: `uv run --group dev pytest test/test_vocabulary_forms.py test/test_vocabulary_model.py -q`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add artmind/vocabulary paths.py artmind/vault.py test/test_vocabulary_forms.py test/test_vocabulary_model.py
git commit -m "feat(vocabulary): file model and name forms"
```

---

### Task 2: Review operations

**Files:**
- Create: `artmind/vocabulary/review.py`
- Test: `test/test_vocabulary_review.py`

- [ ] **Step 1: Write the failing tests**

```python
import pytest

from artmind.vocabulary import review
from artmind.vocabulary.model import Entry, Vocabulary, VocabularyError


def voc():
    return Vocabulary("journal", [
        Entry(id="v-a", name="Mara Quill", entity_class="PERSON", aliases=["Mara"], proposed_aliases=["Mum"],
              documents=4),
        Entry(id="v-b", name="M. Quill", entity_class="PERSON", aliases=["Quill"], documents=2, status="accepted"),
        Entry(id="v-c", name="Northwind Mills", entity_class="ORGANIZATION", documents=3),
    ])


def test_accept_moves_named_proposed_aliases_and_sets_the_narrator():
    v, line = review.accept(voc(), "v-a", aliases=["Mum", "MQ"], narrator=True)
    e = v.get("v-a")
    assert e.status == "accepted" and e.aliases == ["Mara", "Mum", "MQ"] and e.proposed_aliases == []
    assert e.narrator and "accepted" in line


def test_narrator_moves_from_one_entry_to_another():
    v, _ = review.accept(voc(), "v-a", narrator=True)
    v, _ = review.accept(v, "v-b", narrator=True)
    assert not v.get("v-a").narrator and v.get("v-b").narrator


def test_reject_refuses_the_narrator():
    v, _ = review.accept(voc(), "v-a", narrator=True)
    with pytest.raises(VocabularyError, match="narrator"):
        review.reject(v, "v-a")
    v, line = review.reject(voc(), "v-c")
    assert v.get("v-c").status == "rejected" and "rejected" in line


def test_rename_keeps_the_old_name_as_an_alias():
    v, _ = review.rename(voc(), "v-c", "Northwind Mills Ltd")
    e = v.get("v-c")
    assert e.name == "Northwind Mills Ltd" and e.aliases == ["Northwind Mills"]
    with pytest.raises(VocabularyError, match="empty"):
        review.rename(voc(), "v-c", "  ")


def test_merge_folds_the_dropped_entry_into_the_kept_one():
    v, line = review.merge(voc(), "v-a", "v-b")
    assert [e.id for e in v.entries] == ["v-a", "v-c"]
    e = v.get("v-a")
    assert e.aliases == ["Mara", "M. Quill", "Quill"] and e.merged_ids == ["v-b"]
    assert e.status == "accepted" and e.documents == 4      # an accepted side wins; the larger count
    assert "merged" in line


def test_merge_refuses_two_classes_and_itself():
    with pytest.raises(VocabularyError, match="class"):
        review.merge(voc(), "v-a", "v-c")
    with pytest.raises(VocabularyError, match="itself"):
        review.merge(voc(), "v-a", "v-a")


def test_split_moves_one_alias_to_a_new_pending_entry():
    v, line = review.split(voc(), "v-b", "Quill", name="Ada Quill", disambiguator="aunt")
    old, new = v.get("v-b"), v.entries[-1]
    assert old.aliases == []
    assert (new.name, new.entity_class, new.status, new.source, new.split_from, new.aliases, new.disambiguator) == \
        ("Ada Quill", "PERSON", "pending", "user", "v-b", ["Quill"], "aunt")
    with pytest.raises(VocabularyError, match="not an alias"):
        review.split(voc(), "v-b", "Nobody")


def test_operations_never_change_their_input():
    before = voc()
    review.merge(before, "v-a", "v-b")
    assert [e.id for e in before.entries] == ["v-a", "v-b", "v-c"]
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run --group dev pytest test/test_vocabulary_review.py -q`
Expected: FAIL with `ImportError` for `review`.

- [ ] **Step 3: Write `review.py`**

```python
"""Review decisions on a domain vocabulary (spec 2026-12-10 §10.3). Pure: each takes a
`Vocabulary` and returns a new one plus a one-line description for the effect sample.

Rekeying staged observations after a decision is P4's: the links it writes carry entry ids,
and `merged_ids` / `split_from` say which ids a decision folded or split."""
from __future__ import annotations

from artmind.vocabulary.forms import normalise
from artmind.vocabulary.model import Entry, Vocabulary, VocabularyError


def _add_unique(target: list[str], values, *, exclude=()) -> list[str]:
    seen = {normalise(x) for x in [*target, *exclude]}
    out = list(target)
    for value in values:
        text = " ".join(str(value or "").split())
        if text and normalise(text) not in seen:
            seen.add(normalise(text))
            out.append(text)
    return out


def accept(vocab: Vocabulary, entry_id: str, *, aliases=(), narrator: bool = False) -> tuple[Vocabulary, str]:
    v = vocab.copy()
    e = v.get(entry_id)
    e.status = "accepted"
    e.aliases = _add_unique(e.aliases, aliases, exclude=[e.name])
    chosen = {normalise(a) for a in aliases}
    e.proposed_aliases = [a for a in e.proposed_aliases if normalise(a) not in chosen]
    if narrator:
        for other in v.entries:
            other.narrator = other.id == e.id
    return v, f"{e.id} {e.name} -> accepted" + (" (narrator)" if narrator else "")


def reject(vocab: Vocabulary, entry_id: str) -> tuple[Vocabulary, str]:
    v = vocab.copy()
    e = v.get(entry_id)
    if e.narrator:
        raise VocabularyError(f"{e.id} is the narrator; make another entry the narrator first")
    e.status = "rejected"
    return v, f"{e.id} {e.name} -> rejected"


def rename(vocab: Vocabulary, entry_id: str, new_name: str) -> tuple[Vocabulary, str]:
    new_name = " ".join(str(new_name or "").split())
    if not new_name:
        raise VocabularyError("the new name is empty")
    v = vocab.copy()
    e = v.get(entry_id)
    old = e.name
    e.aliases = _add_unique([a for a in e.aliases if normalise(a) != normalise(new_name)], [old],
                            exclude=[new_name])
    e.name = new_name
    return v, f"{e.id} {old} -> {new_name}"


def merge(vocab: Vocabulary, keep_id: str, drop_id: str) -> tuple[Vocabulary, str]:
    if keep_id == drop_id:
        raise VocabularyError("an entry cannot be merged into itself")
    v = vocab.copy()
    keep, drop = v.get(keep_id), v.get(drop_id)
    if keep.entity_class != drop.entity_class:
        raise VocabularyError(f"{keep_id} is {keep.entity_class} and {drop_id} is {drop.entity_class}: "
                              "only entries of one class merge")
    keep.aliases = _add_unique(keep.aliases, [drop.name, *drop.aliases], exclude=[keep.name])
    keep.proposed_aliases = _add_unique(keep.proposed_aliases, drop.proposed_aliases,
                                        exclude=[keep.name, *keep.aliases])
    keep.documents = max(keep.documents, drop.documents)
    keep.merged_ids = [*keep.merged_ids, drop.id, *drop.merged_ids]
    keep.narrator = keep.narrator or drop.narrator
    if "accepted" in (keep.status, drop.status):
        keep.status = "accepted"
    v.entries = [e for e in v.entries if e.id != drop.id]
    return v, f"{drop.id} {drop.name} merged into {keep.id} {keep.name}"


def split(vocab: Vocabulary, entry_id: str, alias: str, *, name: str | None = None,
          disambiguator: str = "") -> tuple[Vocabulary, str]:
    v = vocab.copy()
    e = v.get(entry_id)
    match = next((a for a in e.aliases if normalise(a) == normalise(alias)), None)
    if match is None:
        raise VocabularyError(f"{alias!r} is not an alias of {e.id} {e.name}")
    e.aliases = [a for a in e.aliases if a is not match]
    new_name = " ".join(str(name or match).split())
    new = Entry(id=v.new_id(e.entity_class, new_name), name=new_name, entity_class=e.entity_class,
                status="pending", aliases=[match] if normalise(match) != normalise(new_name) else [],
                source="user", disambiguator=" ".join(str(disambiguator or "").split()), split_from=e.id)
    v.entries.append(new)
    return v, f"{match} split from {e.id} {e.name} as {new.id} {new.name}"
```

- [ ] **Step 4: Run to verify pass**

Run: `uv run --group dev pytest test/test_vocabulary_review.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add artmind/vocabulary/review.py test/test_vocabulary_review.py
git commit -m "feat(vocabulary): review decisions"
```

---

### Task 3: Proposal core (answers to admitted entries)

**Files:**
- Create: `artmind/vocabulary/propose.py`
- Test: `test/test_vocabulary_propose.py`

- [ ] **Step 1: Write the failing tests**

```python
from artmind.vocabulary import propose
from artmind.vocabulary.model import Entry, Vocabulary
from artmind.vocabulary.propose import Document

SCHEMA = {"entity_types": {"PERSON": {"identity": "name"},
                           "ORGANIZATION": {"identity": "name", "admit": "always"},
                           "EMOTION": {"identity": "category"}}}
DOCS = [
    Document("d1", "2024-01-02 notes", "Mara Quill met Tobin Vale. Mara said Mum was well."),
    Document("d2", "2024-01-09 notes", "Lunch with Mara Q and Tobin. Northwind Mills called."),
    Document("d3", "policy_aml", "Tobin Vale signed. Ines Ward visited once."),
]


def answer(*things):
    return {"things": [dict(zip(("name", "class", "forms"), t)) for t in things]}


def run(answers, vocab=None):
    cands, drops = [], {}
    for ans, docs in answers:
        c, d = propose.candidates_from_answer(ans, classes=["ORGANIZATION", "PERSON"], documents=docs,
                                              stems=[x.stem for x in DOCS])
        cands += c
        for k, n in d.items():
            drops[k] = drops.get(k, 0) + n
    groups = propose.group(cands, DOCS)
    return propose.admit(groups, DOCS, SCHEMA, vocab or Vocabulary("journal", [])), drops


def test_recurring_names_become_pending_and_single_ones_stay_out():
    res, _ = run([
        (answer(("Mara Quill", "PERSON", ["Mara", "Mum"]), ("Tobin Vale", "PERSON", ["Tobin"])), DOCS[:1]),
        (answer(("Mara Q", "PERSON", []), ("Tobin", "PERSON", []),
                ("Northwind Mills", "ORGANIZATION", [])), DOCS[1:2]),
        (answer(("Tobin Vale", "PERSON", []), ("Ines Ward", "PERSON", [])), DOCS[2:]),
    ])
    by_name = {e.name: e for e in res.vocabulary.entries}
    assert set(by_name) == {"Mara Quill", "Tobin Vale", "Northwind Mills"}
    mara = by_name["Mara Quill"]
    assert mara.status == "pending" and mara.documents == 2
    assert set(mara.aliases) == {"Mara", "Mara Q"} and mara.proposed_aliases == ["Mum"]   # kin -> proposed
    assert by_name["Tobin Vale"].documents == 3
    assert by_name["Northwind Mills"].documents == 1                                     # admit: always
    assert res.stats["added"] == 3 and res.stats["document_scoped"] == 1                 # Ines Ward


def test_span_check_filename_forms_and_undeclared_classes_are_dropped():
    c, drops = propose.candidates_from_answer(
        answer(("Zed Unknown", "PERSON", []), ("policy_aml", "ORGANIZATION", []), ("Mara Quill", "PLACE", []),
               ("she", "PERSON", [])),
        classes=["ORGANIZATION", "PERSON"], documents=DOCS, stems=[d.stem for d in DOCS])
    assert c == []
    assert drops == {"not_in_text": 1, "filename_form": 1, "undeclared_class": 1, "pronoun": 1}


def test_kin_words_never_join_two_names():
    docs = [Document("a", "a", "Dad and Rex Lane went out."), Document("b", "b", "Dad met Ola Finch. Rex Lane too.")]
    c1, _ = propose.candidates_from_answer(answer(("Rex Lane", "PERSON", ["Dad"])), classes=["PERSON"],
                                           documents=docs[:1], stems=[])
    c2, _ = propose.candidates_from_answer(answer(("Ola Finch", "PERSON", ["Dad"]), ("Rex Lane", "PERSON", [])),
                                           classes=["PERSON"], documents=docs[1:], stems=[])
    groups = propose.group(c1 + c2, docs)
    assert sorted(g.name for g in groups) == ["Ola Finch", "Rex Lane"]


def test_existing_entries_are_updated_not_duplicated_and_rejections_stick():
    vocab = Vocabulary("journal", [
        Entry(id="v-m", name="Mara Quill", entity_class="PERSON", status="accepted"),
        Entry(id="v-t", name="Tobin Vale", entity_class="PERSON", status="rejected"),
    ])
    res, _ = run([(answer(("Mara Quill", "PERSON", ["Mara"]), ("Tobin Vale", "PERSON", [])), DOCS[:1]),
                  (answer(("Mara Q", "PERSON", []), ("Tobin", "PERSON", [])), DOCS[1:2])], vocab)
    m = res.vocabulary.get("v-m")
    assert m.status == "accepted" and m.aliases == [] and set(m.proposed_aliases) == {"Mara", "Mara Q"}
    assert m.documents == 2
    assert res.vocabulary.get("v-t").status == "rejected"
    assert res.stats == {"added": 0, "updated": 1, "previously_rejected": 1, "document_scoped": 0}


def test_admission_is_deterministic():
    a, _ = run([(answer(("Tobin Vale", "PERSON", ["Tobin"])), DOCS[:1]), (answer(("Tobin", "PERSON", [])), DOCS[1:2])])
    b, _ = run([(answer(("Tobin Vale", "PERSON", ["Tobin"])), DOCS[:1]), (answer(("Tobin", "PERSON", [])), DOCS[1:2])])
    assert [e.to_yaml() for e in a.vocabulary.entries] == [e.to_yaml() for e in b.vocabulary.entries]
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run --group dev pytest test/test_vocabulary_propose.py -q`
Expected: FAIL with `ImportError`.

- [ ] **Step 3: Write `propose.py`**

```python
"""Proposal core (spec 2026-12-10 §10.2): model answers -> checked candidates -> groups of
variants -> admitted vocabulary entries. Pure: no file, no LLM.

Admission: every form must occur in the text it came from (span check); file-name forms and
pronouns are dropped; kin words never group names and only become `proposed_aliases`; a group
seen in >= 2 documents (counted by whole-word search, not by the model) becomes `pending`, or
in one document when its class says `admit: always`; a group matching a rejected entry is not
proposed again; a group matching an existing entry updates its count and adds new forms
(as aliases of a pending entry, as proposed aliases of an accepted one)."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from artmind.schema_validate import class_admit
from artmind.vocabulary.forms import PRONOUNS, initial_form, is_filename_form, kin_words, normalise, occurs
from artmind.vocabulary.model import Entry, Vocabulary

MIN_FORM_CHARS = 3        # shorter forms never join two candidates


@dataclass(frozen=True)
class Document:
    id: str
    stem: str
    text: str

    @property
    def normalised(self) -> str:
        return normalise(self.text)


@dataclass
class Candidate:
    entity_class: str
    name: str
    forms: list[str]                       # raw forms that passed the checks (name first when it did)
    kin_forms: list[str] = field(default_factory=list)


@dataclass
class Group:
    entity_class: str
    name: str
    forms: dict[str, str]                  # normalised -> first raw spelling seen
    kin_forms: dict[str, str]


@dataclass
class ProposalResult:
    vocabulary: Vocabulary
    stats: dict[str, int]
    sample: list[str]


def candidates_from_answer(answer, *, classes, documents, stems) -> tuple[list[Candidate], Counter]:
    """Checked candidates from one model answer about `documents` (the window it read)."""
    drops: Counter = Counter()
    texts = [d.normalised for d in documents]
    kin = kin_words()
    out: list[Candidate] = []
    things = answer.get("things") if isinstance(answer, dict) else None
    for thing in things if isinstance(things, list) else []:
        if not isinstance(thing, dict) or not isinstance(thing.get("name"), str):
            drops["malformed"] += 1
            continue
        cls = str(thing.get("class") or "").strip().upper()
        if cls not in classes:
            drops["undeclared_class"] += 1
            continue
        raw_forms = [thing["name"], *[f for f in (thing.get("forms") or []) if isinstance(f, str)]]
        kept, kin_kept, reason = [], [], None
        for raw in raw_forms:
            raw = " ".join(raw.split())
            n = normalise(raw)
            if not n or n in PRONOUNS:
                reason = reason or "pronoun"
            elif is_filename_form(raw, stems):
                reason = reason or "filename_form"
            elif not any(occurs(n, t) for t in texts):
                reason = reason or "not_in_text"
            elif n in kin:
                kin_kept.append(raw)
            else:
                kept.append(raw)
        if kept:
            out.append(Candidate(cls, kept[0], kept, kin_kept))
        else:
            drops[reason or "no_form"] += 1
    return out, drops


def group(candidates: list[Candidate], documents: list[Document]) -> list[Group]:
    """Join candidates of one class that share a normalised form of >= MIN_FORM_CHARS (kin words
    never join), plus a derived first-name + initial form that occurs in the documents and that
    exactly one candidate's name yields."""
    texts = [d.normalised for d in documents]
    derived_by: dict[tuple[str, str], set[int]] = {}
    for i, c in enumerate(candidates):
        for raw in c.forms:
            d = initial_form(raw)
            if d and any(occurs(d, t) for t in texts):
                derived_by.setdefault((c.entity_class, d), set()).add(i)
    parent = list(range(len(candidates)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    owner: dict[tuple[str, str], int] = {}
    extra: dict[int, set[str]] = {}
    for (cls, d), members in derived_by.items():
        if len({normalise(candidates[i].name) for i in members}) == 1:
            for i in members:
                extra.setdefault(i, set()).add(d)
    for i, c in enumerate(candidates):
        keys = {normalise(f) for f in c.forms} | extra.get(i, set())
        for k in sorted(keys):
            if len(k) < MIN_FORM_CHARS:
                continue
            if (c.entity_class, k) in owner:
                parent[find(i)] = find(owner[(c.entity_class, k)])
            else:
                owner[(c.entity_class, k)] = i
    buckets: dict[int, list[int]] = {}
    for i in range(len(candidates)):
        buckets.setdefault(find(i), []).append(i)
    groups = []
    for members in buckets.values():
        names = Counter(candidates[i].name for i in members)
        name = max(sorted(names), key=lambda n: (names[n], len(n)))
        forms: dict[str, str] = {}
        kin: dict[str, str] = {}
        for i in members:
            for raw in candidates[i].forms:
                forms.setdefault(normalise(raw), raw)
            for raw in candidates[i].kin_forms:
                kin.setdefault(normalise(raw), raw)
        groups.append(Group(candidates[members[0]].entity_class, name, forms, kin))
    return sorted(groups, key=lambda g: (g.entity_class, normalise(g.name)))


def _document_count(g: Group, documents: list[Document]) -> int:
    return sum(1 for d in documents if any(occurs(f, d.normalised) for f in g.forms))


def admit(groups: list[Group], documents: list[Document], schema: dict, vocab: Vocabulary) -> ProposalResult:
    v = vocab.copy()
    stats = {"added": 0, "updated": 0, "previously_rejected": 0, "document_scoped": 0}
    sample: list[str] = []
    for g in groups:
        df = _document_count(g, documents)
        keys = set(g.forms)
        matches = [e for e in v.entries if e.entity_class == g.entity_class and e.forms() & keys]
        if any(e.status == "rejected" for e in matches):
            stats["previously_rejected"] += 1
            continue
        if matches:
            e = sorted(matches, key=lambda x: x.id)[0]
            new = [raw for n, raw in g.forms.items() if n not in e.forms()]
            if e.status == "pending":
                e.aliases = e.aliases + [r for r in new if normalise(r) != normalise(e.name)]
            else:
                known = {normalise(x) for x in e.proposed_aliases}
                e.proposed_aliases = e.proposed_aliases + [r for r in new if normalise(r) not in known]
            known = {normalise(x) for x in [e.name, *e.aliases, *e.proposed_aliases]}
            e.proposed_aliases = e.proposed_aliases + [r for n, r in g.kin_forms.items() if n not in known]
            e.documents = df
            stats["updated"] += 1
            sample.append(f"{e.id} {e.name}: {df} documents")
            continue
        if df < 2 and class_admit(schema, g.entity_class) != "always":
            stats["document_scoped"] += 1
            continue
        e = Entry(id=v.new_id(g.entity_class, g.name), name=g.name, entity_class=g.entity_class,
                  aliases=[raw for n, raw in g.forms.items() if n != normalise(g.name)],
                  proposed_aliases=list(g.kin_forms.values()), documents=df)
        v.entries.append(e)
        stats["added"] += 1
        sample.append(f"{e.id} {e.name} ({e.entity_class}) -> pending, {df} documents")
    return ProposalResult(v, stats, sample)
```

- [ ] **Step 4: Run to verify pass**

Run: `uv run --group dev pytest test/test_vocabulary_propose.py -q`
Expected: PASS. If `test_recurring_names_become_pending_and_single_ones_stay_out` fails on Tobin's count, check that "Tobin" (6 chars) groups "Tobin Vale" and "Tobin": both share the form `tobin` only through the first answer's `forms`, which is the intended join.

- [ ] **Step 5: Commit**

```bash
git add artmind/vocabulary/propose.py test/test_vocabulary_propose.py
git commit -m "feat(vocabulary): proposal grouping and admission rules"
```

---

### Task 4: Proposal sources (documents, windows, prompt, cache, call)

**Files:**
- Create: `artmind/vocabulary/sources.py`
- Test: `test/test_vocabulary_sources.py`

The documents of a domain come from staging when it has any (`<KG_DIR>/<domain>/<folder>/chunks.json`, the chunk texts joined in order; the folder is the id and its stem before `~` is the stem), otherwise from the vault's notes the manifest maps to the domain (front matter stripped; the vault-relative path is the id). A mapped non-markdown file with no staging is counted in `unconverted`: its text exists only after conversion.

- [ ] **Step 1: Write the failing tests**

```python
import json

import pytest

import paths
from artmind.vocabulary import sources
from artmind.vocabulary.model import VocabularyError
from artmind.vocabulary.propose import Document


@pytest.fixture
def kg(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "KG_DIR", tmp_path / "kg")
    monkeypatch.setattr(paths, "LOGS_DIR", tmp_path / "logs")
    return tmp_path / "kg"


def stage(kg, domain, folder, *texts):
    d = kg / domain / folder
    d.mkdir(parents=True)
    (d / "chunks.json").write_text(json.dumps([{"id": f"{folder}_{i}", "text": t} for i, t in enumerate(texts)]))


def test_documents_come_from_staging(kg):
    stage(kg, "journal", "note-a~0123456789ab", "Mara Quill.", "Tobin Vale.")
    stage(kg, "journal", "note-b", "Ines Ward.")
    docs, info = sources.documents("journal")
    assert [(d.id, d.stem) for d in docs] == [("note-a~0123456789ab", "note-a"), ("note-b", "note-b")]
    assert docs[0].text == "Mara Quill.\n\nTobin Vale." and info == {"source": "staging", "unconverted": 0}
    docs, _ = sources.documents("journal", match="note-b*")
    assert [d.id for d in docs] == ["note-b"]


def test_documents_fall_back_to_mapped_vault_notes(kg, tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    (vault / ".artmind").mkdir(parents=True)
    (vault / ".artmind" / "vault.yaml").write_text("ingest:\n  mappings:\n    - {path: 'Journal/**', domain: journal}\n")
    (vault / "Journal").mkdir()
    (vault / "Journal" / "a.md").write_text("---\ntitle: x\n---\nMara Quill came.\n")
    (vault / "Journal" / "scan.pdf").write_bytes(b"%PDF")
    (vault / "Other.md").write_text("Not mapped.")
    monkeypatch.setattr(paths, "ARTMIND_VAULT_DIR", vault)
    docs, info = sources.documents("journal")
    assert [(d.id, d.stem, d.text.strip()) for d in docs] == [("Journal/a.md", "a", "Mara Quill came.")]
    assert info == {"source": "vault", "unconverted": 1}


def test_windows_pack_small_documents_and_split_long_ones():
    docs = [Document("a", "a", "x" * 100), Document("b", "b", "y" * 100),
            Document("c", "c", ("z" * 300 + "\n\n") * 2)]
    ws = sources.windows(docs, size=400)
    assert [w.doc_ids for w in ws] == [["a", "b"], ["c"], ["c"]]
    assert all(len(w.body) <= 400 for w in ws)


def test_window_chars_reads_and_checks_the_variable(monkeypatch):
    monkeypatch.delenv("ARTMIND_VOCAB_WINDOW_CHARS", raising=False)
    assert sources.window_chars() == sources.WINDOW_CHARS
    monkeypatch.setenv("ARTMIND_VOCAB_WINDOW_CHARS", "nope")
    with pytest.raises(VocabularyError, match="ARTMIND_VOCAB_WINDOW_CHARS"):
        sources.window_chars()


def test_prompt_lists_classes_and_never_the_file_names():
    w = sources.windows([Document("Journal/secret-file.md", "secret-file", "Mara Quill.")], size=8000)[0]
    schema = {"entity_types": {"PERSON": {"identity": "name", "description": "A person."}}}
    p = sources.prompt("journal", schema, ["PERSON"], w)
    assert "PERSON: A person." in p and "Mara Quill." in p and "secret-file" not in p
    assert '"things"' in p


def test_ask_caches_by_model_and_prompt(kg, monkeypatch):
    calls = []
    monkeypatch.setattr(sources, "_call", lambda model, text: calls.append(text) or '{"things": []}')
    assert sources.ask("m", "prompt one") == {"things": []}
    assert sources.ask("m", "prompt one") == {"things": []}
    assert sources.ask("m2", "prompt one") == {"things": []}
    assert len(calls) == 2
    assert sources.is_cached("m", "prompt one") and not sources.is_cached("m", "other")
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run --group dev pytest test/test_vocabulary_sources.py -q`
Expected: FAIL with `ImportError`.

- [ ] **Step 3: Write `sources.py`**

```python
"""Inputs to `vocabulary propose`: the domain's documents, the windows sent to the model, the
prompt, and the answer cache (`logs/vocabulary-cache/<sha>.json`, private, never pruned). The
window text goes to the configured provider (spec 2026-12-10 §10.2)."""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

import paths
from artmind.vocabulary.model import VocabularyError
from artmind.vocabulary.propose import Document

WINDOW_CHARS = 8000
WINDOW_ENV = "ARTMIND_VOCAB_WINDOW_CHARS"
PROMPT_VERSION = 1


def window_chars() -> int:
    raw = os.environ.get(WINDOW_ENV)
    if raw is None or raw == "":
        return WINDOW_CHARS
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if not 1000 <= value <= 60000:
        raise VocabularyError(f"{WINDOW_ENV} must be a whole number from 1000 to 60000, not {raw!r}")
    return value


def _staged(domain: str) -> list[Document]:
    out = []
    for f in sorted((Path(paths.KG_DIR) / domain).glob("*/chunks.json")):
        chunks = json.loads(f.read_text(encoding="utf-8")) or []
        text = "\n\n".join(str(c.get("text") or "") for c in chunks if isinstance(c, dict))
        folder = f.parent.name
        out.append(Document(folder, folder.split("~", 1)[0], text))
    return out


def _vault_notes(domain: str) -> tuple[list[Document], int]:
    from artmind import manifest
    from artmind.ingest import _parse_md_frontmatter

    root = getattr(paths, "ARTMIND_VAULT_DIR", None)
    if not root:
        return [], 0
    root = Path(root)
    m = manifest.load(root)
    docs, unconverted = [], 0
    for f in sorted(p for p in root.rglob("*") if p.is_file() and ".artmind" not in p.relative_to(root).parts):
        rel = f.relative_to(root).as_posix()
        if m.domain_for(rel) != domain:
            continue
        if f.suffix.lower() != ".md":
            unconverted += 1
            continue
        _, body = _parse_md_frontmatter(f.read_text(encoding="utf-8", errors="replace"))
        docs.append(Document(rel, f.stem, body))
    return docs, unconverted


def documents(domain: str, *, match: str | None = None) -> tuple[list[Document], dict]:
    staged = _staged(domain)
    if staged:
        docs, info = staged, {"source": "staging", "unconverted": 0}
    else:
        docs, unconverted = _vault_notes(domain)
        info = {"source": "vault", "unconverted": unconverted}
    if match:
        docs = [d for d in docs if fnmatch.fnmatch(d.id, match)]
    return docs, info


@dataclass
class Window:
    doc_ids: list[str] = field(default_factory=list)
    parts: list[str] = field(default_factory=list)

    @property
    def body(self) -> str:
        return "\n\n".join(self.parts)


def _pieces(text: str, size: int) -> list[str]:
    if len(text) <= size:
        return [text]
    pieces, cur = [], ""
    for para in text.split("\n\n"):
        while len(para) > size:
            if cur:
                pieces.append(cur)
                cur = ""
            pieces.append(para[:size])
            para = para[size:]
        if cur and len(cur) + 2 + len(para) > size:
            pieces.append(cur)
            cur = ""
        cur = f"{cur}\n\n{para}" if cur else para
    if cur:
        pieces.append(cur)
    return pieces


def windows(docs: list[Document], *, size: int) -> list[Window]:
    """Small documents packed together up to `size` characters of text; a longer document is
    cut at paragraph breaks into windows of its own."""
    out: list[Window] = []
    cur = Window()
    for d in docs:
        pieces = _pieces(d.text, size)
        if len(pieces) > 1:
            if cur.doc_ids:
                out.append(cur)
                cur = Window()
            out.extend(Window([d.id], [p]) for p in pieces)
            continue
        if cur.doc_ids and len(cur.body) + 2 + len(d.text) > size:
            out.append(cur)
            cur = Window()
        cur.doc_ids.append(d.id)
        cur.parts.append(d.text)
    if cur.doc_ids:
        out.append(cur)
    return out


def prompt(domain: str, schema: dict, classes: list[str], window: Window) -> str:
    types = schema.get("entity_types") or {}
    lines = "\n".join(f"  {c}: {' '.join(str((types.get(c) or {}).get('description') or '').split())[:160]}"
                      for c in classes)
    text = "\n\n".join(f'<document n="{i + 1}">\n{part}\n</document>' for i, part in enumerate(window.parts))
    return f"""You are listing the named things a knowledge graph for the "{domain}" domain should know.

Read the documents below and list every specific, named thing that belongs to one of these classes:
{lines}

For each thing give:
- "name": the fullest name the documents use for it
- "class": one class from the list above
- "forms": every other way these documents write it, copied exactly as written (short names, abbreviations, initials)

Leave out generic nouns ("the manager", "the bank" with no name), pronouns, and file names or document titles.
Reply with JSON only: {{"things": [{{"name": "...", "class": "...", "forms": ["..."]}}]}}

{text}
"""


def cache_key(model: str, text: str) -> str:
    return hashlib.sha256(f"{PROMPT_VERSION}|{model}|{text}".encode()).hexdigest()


def _cache_file(model: str, text: str) -> Path:
    return Path(paths.LOGS_DIR) / "vocabulary-cache" / f"{cache_key(model, text)}.json"


def is_cached(model: str, text: str) -> bool:
    return _cache_file(model, text).is_file()


def _call(model: str, text: str) -> str:
    from artmind.extraction import call_llm

    return call_llm(model, text, call_type="vocabulary")


def ask(model: str, text: str) -> dict:
    f = _cache_file(model, text)
    if f.is_file():
        return json.loads(f.read_text(encoding="utf-8"))
    from artmind.extraction import parse_json_response

    answer = parse_json_response(_call(model, text)) or {}
    if not isinstance(answer, dict):
        answer = {}
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(answer, ensure_ascii=False), encoding="utf-8")
    return answer
```

- [ ] **Step 4: Run to verify pass**

Run: `uv run --group dev pytest test/test_vocabulary_sources.py -q`
Expected: PASS. If `_parse_md_frontmatter` returns `(meta, body)` with the body keeping a leading newline, the test strips it; do not change ingest.

- [ ] **Step 5: Commit**

```bash
git add artmind/vocabulary/sources.py test/test_vocabulary_sources.py
git commit -m "feat(vocabulary): proposal documents, windows, prompt and answer cache"
```

---

### Task 5: The `vocabulary` CLI group (read and review commands)

**Files:**
- Modify: `artmind/cli.py` (new group after the `preprocess names` commands; `COMMAND_GROUPS`)
- Modify: `artmind/cli_conventions.py` (`EFFECT_KINDS`, `WRITE_COMMANDS`)
- Create: `test/_vocabulary_cli.py`, `test/test_vocabulary_cli.py`, `test/test_dry_run_vocabulary_{accept,reject,rename,merge,split}.py`

- [ ] **Step 1: Write the fixture and failing tests**

`test/_vocabulary_cli.py`:

```python
"""Shared set-up for the `artmind vocabulary` CLI tests. Invented names only."""
import json

import pytest
import yaml
from click.testing import CliRunner

import paths
from artmind.cli import cli

SCHEMA = """\
domain: journal
entity_types:
  PERSON: {identity: name, description: A person.}
  ORGANIZATION: {identity: name, admit: always, description: An organisation.}
  EMOTION: {identity: category, description: A feeling.}
"""


@pytest.fixture
def voc_home(tmp_path, monkeypatch):
    schemas = tmp_path / "schemas"
    schemas.mkdir()
    (schemas / "journal_schema.yaml").write_text(SCHEMA)
    for name, value in {"DOMAIN_VOCABULARY_DIR": tmp_path / "vocabulary", "DOMAIN_SCHEMAS_DIR": schemas,
                        "DOMAIN_PLAN_DIR": tmp_path / "plan", "LOGS_DIR": tmp_path / "logs",
                        "KG_DIR": tmp_path / "kg"}.items():
        monkeypatch.setattr(paths, name, value)
    return tmp_path


def seed(root, *entries):
    d = root / "vocabulary"
    d.mkdir(exist_ok=True)
    (d / "journal.yaml").write_text(yaml.safe_dump({"format": 1, "domain": "journal", "entries": list(entries)}))
    return d / "journal.yaml"


def stage(root, folder, *texts):
    d = root / "kg" / "journal" / folder
    d.mkdir(parents=True)
    (d / "chunks.json").write_text(json.dumps([{"id": f"{folder}_{i}", "text": t} for i, t in enumerate(texts)]))


def run(*args, code=0):
    r = CliRunner().invoke(cli, ["vocabulary", *args, "--compact"])
    assert r.exit_code == code, r.output
    lines = [ln for ln in r.stdout.splitlines() if ln.startswith("{")]
    return json.loads(lines[-1]) if lines else r
```

`test/test_vocabulary_cli.py`:

```python
import yaml

from _vocabulary_cli import run, seed, voc_home  # noqa: F401

MARA = {"id": "v-a", "name": "Mara Quill", "class": "PERSON", "status": "pending", "aliases": ["Mara"],
        "documents": 3, "source": "proposal"}
TOBIN = {"id": "v-b", "name": "Tobin Vale", "class": "PERSON", "status": "accepted", "documents": 2,
         "source": "proposal"}


def test_list_filters_and_carries_the_listing_keys(voc_home):
    seed(voc_home, MARA, TOBIN)
    out = run("list", "--domain", "journal", "--status", "pending")
    assert out["command"] == "vocabulary list" and out["rows_total"] == 1 and out["truncated"] is False
    assert [r["id"] for r in out["rows"]] == ["v-a"]
    assert run("list", "--domain", "journal", "--limit", "1")["truncated"] is True


def test_show_returns_one_entry_or_names_the_missing_id(voc_home):
    seed(voc_home, MARA)
    assert run("show", "v-a", "--domain", "journal")["entry"]["name"] == "Mara Quill"
    r = run("show", "v-zz", "--domain", "journal", code=1)
    assert "no entry v-zz" in r.output


def test_review_commands_write_the_file(voc_home):
    f = seed(voc_home, MARA, TOBIN)
    run("accept", "v-a", "--domain", "journal", "--alias", "MQ", "--narrator")
    run("rename", "v-b", "--domain", "journal", "--name", "Tobin R. Vale")
    run("merge", "v-a", "v-b", "--domain", "journal")
    entries = yaml.safe_load(f.read_text())["entries"]
    assert len(entries) == 1 and entries[0]["narrator"] is True and entries[0]["merged_ids"] == ["v-b"]
    run("split", "v-a", "--domain", "journal", "--alias", "MQ", "--name", "Max Quill")
    run("reject", yaml.safe_load(f.read_text())["entries"][1]["id"], "--domain", "journal")
    assert yaml.safe_load(f.read_text())["entries"][1]["status"] == "rejected"


def test_a_bad_file_is_a_clean_error(voc_home):
    (voc_home / "vocabulary").mkdir()
    (voc_home / "vocabulary" / "journal.yaml").write_text("format: 9\n")
    r = run("list", "--domain", "journal", code=1)
    assert "format 1" in r.output
```

Each `test/test_dry_run_vocabulary_<cmd>.py` follows this shape; `accept` shown, the others change only the arguments, the sample line and the assertion on the file:

```python
"""`vocabulary accept --dryRun`: reports the decision, writes nothing."""
import yaml

from _dry_run import assert_effect_shape
from _vocabulary_cli import run, seed, voc_home  # noqa: F401

MARA = {"id": "v-a", "name": "Mara Quill", "class": "PERSON", "status": "pending", "documents": 3,
        "source": "proposal", "proposed_aliases": ["Mum"]}


def test_dry_run_writes_nothing_and_matches_the_real_effect(voc_home):
    f = seed(voc_home, MARA)
    before = f.read_text()
    args = ("accept", "v-a", "--domain", "journal", "--alias", "Mum")
    dry = run(*args, "--dryRun")
    assert dry["dry_run"] is True and f.read_text() == before
    assert_effect_shape(dry["effect"])
    assert dry["effect"]["changes"] == [{"kind": "vocabulary_entry", "count": 1,
                                         "sample": ["v-a Mara Quill -> accepted"]}]
    assert dry["effect"]["records"] == [str(f)] and dry["effect"]["reversible"] is True
    real = run(*args)
    assert yaml.safe_load(f.read_text())["entries"][0]["aliases"] == ["Mum"]
    assert real["effect"] == dry["effect"]
```

The other four:

| File | `args` | sample | file check after the real run |
|---|---|---|---|
| `test_dry_run_vocabulary_reject.py` | `("reject", "v-a", "--domain", "journal")` | `"v-a Mara Quill -> rejected"` | `entries[0]["status"] == "rejected"` |
| `test_dry_run_vocabulary_rename.py` | `("rename", "v-a", "--domain", "journal", "--name", "Mara J. Quill")` | `"v-a Mara Quill -> Mara J. Quill"` | `entries[0]["name"] == "Mara J. Quill"` |
| `test_dry_run_vocabulary_merge.py` (seed MARA and `{"id": "v-b", "name": "M. Quill", "class": "PERSON"}`) | `("merge", "v-a", "v-b", "--domain", "journal")` | `"v-b M. Quill merged into v-a Mara Quill"` | `len(entries) == 1` |
| `test_dry_run_vocabulary_split.py` (seed MARA with `"aliases": ["MQ"]`) | `("split", "v-a", "--domain", "journal", "--alias", "MQ", "--name", "Max Quill")` | read it from the dry run: `dry["effect"]["changes"][0]["sample"][0].startswith("MQ split from v-a Mara Quill as v-")` | `entries[1]["name"] == "Max Quill"` |

- [ ] **Step 2: Run to verify failure**

Run: `uv run --group dev pytest test/test_vocabulary_cli.py test/test_dry_run_vocabulary_accept.py -q`
Expected: FAIL (`No such command 'vocabulary'`).

- [ ] **Step 3: Register effect kinds and writes**

In `artmind/cli_conventions.py`, add `"vocabulary_entry", "vocabulary_proposal",` to `EFFECT_KINDS`, and add to the tier-1 tuple of `WRITE_COMMANDS`:

```python
        "vocabulary propose", "vocabulary accept", "vocabulary reject", "vocabulary rename",
        "vocabulary merge", "vocabulary split",
```

- [ ] **Step 4: Add the group and the read and review commands**

In `artmind/cli.py`, after the `preprocess names reject` command:

```python
# ── vocabulary (spec 2026-12-10 §10) ─────────────────────────────────────────


@cli.group("vocabulary")
def vocabulary_group() -> None:
    """The domain vocabulary: the reviewed list of named things a domain knows (spec 2026-12-10 §10).
    `propose` reads the domain's documents (LLM); every other write is a review decision on
    `domains/vocabulary/<domain>.yaml`."""


def _vocabulary_load(domain: str):
    from artmind.vocabulary import model

    try:
        return model.load(domain)
    except model.VocabularyError as exc:
        raise click.ClickException(str(exc)) from exc


def _vocabulary_decide(domain: str, dry_run: bool, compact: bool, action) -> None:
    """Run one pure review action, save unless a dry run, print the entry and the effect."""
    from artmind.vocabulary import model

    vocab = _vocabulary_load(domain)
    try:
        new, line = action(vocab)
        model.check(new)
        path = model.vocabulary_file(domain)
    except model.VocabularyError as exc:
        raise click.ClickException(str(exc)) from exc
    effect = Effect(summary=f"{line} in {path}", changes=[Change("vocabulary_entry", 1, [line])],
                    reversible=True, travels=True, records=[str(path)])
    if not dry_run:
        model.save(new)
    payload = {"domain": domain, "path": str(path), "decision": line,
               "next": f"artmind vocabulary list --domain {shlex.quote(domain)} --status pending"}
    _echo_json(with_effect(payload, effect, dry_run=dry_run), compact)


@vocabulary_group.command("list")
@click.option("--domain", "domain", required=True, help="Domain whose vocabulary to list")
@click.option("--status", type=click.Choice(["accepted", "pending", "rejected"]), default=None,
              help="Only entries with this status")
@click.option("--entityClass", "entity_class", default=None, help="Only entries of this class (PERSON)")
@click.option("--limit", type=click.IntRange(1, 5000), default=500, show_default=True, help="Most rows to print")
@compact_option
def vocabulary_list(domain: str, status: str | None, entity_class: str | None, limit: int, compact: bool) -> None:
    """List vocabulary entries, pending first, then by class and name."""
    vocab = _vocabulary_load(domain)
    rows = [e for e in vocab.entries if (status is None or e.status == status)
            and (entity_class is None or e.entity_class == entity_class.strip().upper())]
    order = {"pending": 0, "accepted": 1, "rejected": 2}
    rows.sort(key=lambda e: (order[e.status], e.entity_class, e.name.casefold()))
    _echo_json({"domain": domain, "rows": [e.to_json() for e in rows[:limit]], "rows_total": len(rows),
                "truncated": len(rows) > limit, "warnings": [], "next": None}, compact)


@vocabulary_group.command("show")
@click.argument("entry_id")
@click.option("--domain", "domain", required=True, help="Domain whose vocabulary holds the entry")
@compact_option
def vocabulary_show(entry_id: str, domain: str, compact: bool) -> None:
    """Show one vocabulary entry."""
    from artmind.vocabulary import model

    vocab = _vocabulary_load(domain)
    try:
        entry = vocab.get(entry_id)
    except model.VocabularyError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json({"domain": domain, "entry": entry.to_json(), "warnings": [], "next": None}, compact)


@vocabulary_group.command("accept")
@click.argument("entry_id")
@click.option("--domain", "domain", required=True, help="Domain whose vocabulary holds the entry")
@click.option("--alias", "aliases", multiple=True, help="Add an alias (repeatable); a proposed alias moves to aliases")
@click.option("--narrator", is_flag=True, help="Make this entry the domain's narrator (first-person author)")
@dry_run_option("Report the decision; write nothing", legacy=False)
@compact_option
def vocabulary_accept(entry_id: str, domain: str, aliases: tuple[str, ...], narrator: bool, dry_run: bool,
                      compact: bool) -> None:
    """Accept an entry; extraction links mentions to it."""
    from artmind.vocabulary import review

    _vocabulary_decide(domain, dry_run, compact,
                       lambda v: review.accept(v, entry_id, aliases=aliases, narrator=narrator))


@vocabulary_group.command("reject")
@click.argument("entry_id")
@click.option("--domain", "domain", required=True, help="Domain whose vocabulary holds the entry")
@dry_run_option("Report the decision; write nothing", legacy=False)
@compact_option
def vocabulary_reject(entry_id: str, domain: str, dry_run: bool, compact: bool) -> None:
    """Reject an entry; `propose` does not offer its names again."""
    from artmind.vocabulary import review

    _vocabulary_decide(domain, dry_run, compact, lambda v: review.reject(v, entry_id))


@vocabulary_group.command("rename")
@click.argument("entry_id")
@click.option("--domain", "domain", required=True, help="Domain whose vocabulary holds the entry")
@click.option("--name", "new_name", required=True, help="The new name; the old one becomes an alias")
@dry_run_option("Report the decision; write nothing", legacy=False)
@compact_option
def vocabulary_rename(entry_id: str, domain: str, new_name: str, dry_run: bool, compact: bool) -> None:
    """Rename an entry, keeping the old name as an alias."""
    from artmind.vocabulary import review

    _vocabulary_decide(domain, dry_run, compact, lambda v: review.rename(v, entry_id, new_name))


@vocabulary_group.command("merge")
@click.argument("keep_id")
@click.argument("drop_id")
@click.option("--domain", "domain", required=True, help="Domain whose vocabulary holds the entries")
@dry_run_option("Report the decision; write nothing", legacy=False)
@compact_option
def vocabulary_merge(keep_id: str, drop_id: str, domain: str, dry_run: bool, compact: bool) -> None:
    """Fold DROP_ID into KEEP_ID: its name and aliases become KEEP_ID's aliases."""
    from artmind.vocabulary import review

    _vocabulary_decide(domain, dry_run, compact, lambda v: review.merge(v, keep_id, drop_id))


@vocabulary_group.command("split")
@click.argument("entry_id")
@click.option("--domain", "domain", required=True, help="Domain whose vocabulary holds the entry")
@click.option("--alias", "alias", required=True, help="The alias that names someone else")
@click.option("--name", "new_name", default=None, help="Name of the new entry (default: the alias)")
@click.option("--disambiguator", default="", help="What tells the two apart (a role, a surname)")
@dry_run_option("Report the decision; write nothing", legacy=False)
@compact_option
def vocabulary_split(entry_id: str, domain: str, alias: str, new_name: str | None, disambiguator: str,
                     dry_run: bool, compact: bool) -> None:
    """Move one alias of an entry to a new pending entry."""
    from artmind.vocabulary import review

    _vocabulary_decide(domain, dry_run, compact,
                       lambda v: review.split(v, entry_id, alias, name=new_name, disambiguator=disambiguator))
```

Use the names `Effect`, `Change`, `with_effect`, `dry_run_option`, `compact_option`, `_echo_json` and `shlex` the way the `preprocess names` commands already do in `cli.py` (they are imported at module level there; if one is not, import it beside the existing ones).

In `COMMAND_GROUPS`, change the Curation row to `{"name": "Curation", "commands": ["sameas", "vocabulary"]}` and add:

```python
    "artmind vocabulary": [
        {"name": "Build", "commands": ["propose"]},
        {"name": "Read", "commands": ["list", "show"]},
        {"name": "Review", "commands": ["accept", "merge", "rename", "split", "reject"]},
    ],
```

`propose` is added in Task 6; until then `test_cli_guide.py` may report it missing from the group: add the row now and the command in Task 6, and run that test at the end of Task 6.

- [ ] **Step 5: Run to verify pass**

Run: `uv run --group dev pytest test/test_vocabulary_cli.py test/test_dry_run_vocabulary_accept.py test/test_dry_run_vocabulary_reject.py test/test_dry_run_vocabulary_rename.py test/test_dry_run_vocabulary_merge.py test/test_dry_run_vocabulary_split.py -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add artmind/cli.py artmind/cli_conventions.py test/_vocabulary_cli.py test/test_vocabulary_cli.py test/test_dry_run_vocabulary_*.py
git commit -m "feat(vocabulary): list, show and review commands"
```

---

### Task 6: `vocabulary propose` and the narrator reader

**Files:**
- Modify: `artmind/cli.py` (the `propose` command), `artmind/domain_config.py` (`narrator`)
- Create: `test/test_dry_run_vocabulary_propose.py`, `test/test_domain_config_narrator_vocabulary.py`
- Modify: `test/test_vocabulary_cli.py` (propose end to end)

- [ ] **Step 1: Write the failing tests**

`test/test_dry_run_vocabulary_propose.py`:

```python
"""`vocabulary propose --dryRun`: counts documents, windows and calls; no LLM call, no file."""
import json

from _dry_run import assert_effect_shape
from _vocabulary_cli import run, stage, voc_home  # noqa: F401
from artmind.vocabulary import sources

ANSWER = {"things": [{"name": "Mara Quill", "class": "PERSON", "forms": ["Mara"]},
                     {"name": "Northwind Mills", "class": "ORGANIZATION", "forms": []},
                     {"name": "Ines Ward", "class": "PERSON", "forms": []}]}


def test_dry_run_makes_no_call_and_writes_nothing(voc_home, monkeypatch):
    stage(voc_home, "a", "Mara Quill came. Northwind Mills called.")
    stage(voc_home, "b", "Mara was late. Ines Ward waved.")
    calls = []
    monkeypatch.setattr(sources, "_call", lambda model, text: calls.append(1) or json.dumps(ANSWER))
    dry = run("propose", "--domain", "journal", "--dryRun")
    assert dry["dry_run"] is True and calls == [] and not (voc_home / "vocabulary").exists()
    assert_effect_shape(dry["effect"])
    assert dry["documents"] == 2 and dry["windows"] == 1 and dry["effect"]["llm"]["calls"] == 1
    real = run("propose", "--domain", "journal")
    assert calls == [1] and real["effect"] == dry["effect"]
    assert real["stats"] == {"added": 2, "updated": 0, "previously_rejected": 0, "document_scoped": 1}
    again = run("propose", "--domain", "journal", "--dryRun")
    assert again["effect"]["llm"]["calls"] == 0                     # answers are cached
```

Append to `test/test_vocabulary_cli.py`:

```python
def test_propose_refuses_a_schema_with_no_name_classes(voc_home):
    (voc_home / "schemas" / "journal_schema.yaml").write_text(
        "domain: journal\nentity_types:\n  EMOTION: {identity: category}\n")
    r = run("propose", "--domain", "journal", code=1)
    assert "no class with identity name" in r.output


def test_propose_with_no_documents_says_so(voc_home):
    out = run("propose", "--domain", "journal", "--dryRun")
    assert out["documents"] == 0 and out["effect"]["llm"]["calls"] == 0
    assert any("no documents" in w for w in out["warnings"])
```

`test/test_domain_config_narrator_vocabulary.py`:

```python
import yaml

import paths
from artmind import domain_config


def test_the_vocabulary_narrator_wins_over_the_plan_config(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "DOMAIN_PLAN_DIR", tmp_path / "plan")
    monkeypatch.setattr(paths, "DOMAIN_VOCABULARY_DIR", tmp_path / "vocabulary")
    (tmp_path / "plan").mkdir()
    (tmp_path / "plan" / "journal.yaml").write_text(yaml.safe_dump(
        {"narrator": {"entity_class": "PERSON", "name": "Old Name"}}))
    assert domain_config.narrator("journal")["name"] == "Old Name"
    (tmp_path / "vocabulary").mkdir()
    (tmp_path / "vocabulary" / "journal.yaml").write_text(yaml.safe_dump({"format": 1, "domain": "journal",
        "entries": [{"id": "v-a", "name": "Mara Quill", "class": "PERSON", "status": "accepted",
                     "aliases": ["Mara", "mara"], "narrator": True}]}))
    assert domain_config.narrator("journal") == {"entity_class": "PERSON", "name": "Mara Quill", "aliases": ["Mara"]}
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run --group dev pytest test/test_dry_run_vocabulary_propose.py test/test_domain_config_narrator_vocabulary.py test/test_vocabulary_cli.py -q`
Expected: FAIL (`No such command 'propose'`; narrator returns `Old Name`).

- [ ] **Step 3: Write the `propose` command**

In `artmind/cli.py`, inside the vocabulary section:

```python
@vocabulary_group.command("propose")
@click.option("--domain", "domain", required=True, help="Domain whose documents to read")
@click.option("--match", "match", default=None, help="Only documents whose id matches this glob")
@dry_run_option("Count documents, windows and LLM calls; call nothing, write nothing", legacy=False)
@compact_option
def vocabulary_propose(domain: str, match: str | None, dry_run: bool, compact: bool) -> None:
    """Propose names for a domain's vocabulary from its documents: one LLM call per window of
    text (answers cached under logs/vocabulary-cache/). Recurring names, and names of classes
    declared `admit: always`, are added as pending; review decides the rest. The window text goes
    to the configured provider."""
    import paths
    from artmind.temporal import load_schema
    from artmind.topics.shape import estimate_cost
    from artmind.vocabulary import model, propose, sources
    from utils.functions import load_env, resolve_llm_model

    schema = load_schema(domain, schemas_dir=paths.DOMAIN_SCHEMAS_DIR) or {}
    classes = model.classes(schema)
    if not classes:
        raise click.ClickException(f"the {domain} schema declares no class with identity name; nothing to propose")
    try:
        vocab = model.load(domain)
        path = model.vocabulary_file(domain)
        size = sources.window_chars()
    except model.VocabularyError as exc:
        raise click.ClickException(str(exc)) from exc
    docs, info = sources.documents(domain, match=match)
    wins = sources.windows(docs, size=size)
    llm_model = resolve_llm_model(load_env())
    prompts = [sources.prompt(domain, schema, classes, w) for w in wins]
    uncached = [p for p in prompts if not sources.is_cached(llm_model, p)]
    warnings = []
    if not docs:
        warnings.append(f"no documents for {domain}: nothing staged and no vault note mapped to it")
    if info["unconverted"]:
        warnings.append(f"{info['unconverted']} mapped files are not converted yet; ingest them first to include them")
    effect = Effect(
        summary=(f"propose names for {domain} from {len(docs)} documents in {len(wins)} windows "
                 f"({len(uncached)} LLM calls); recurring names are added to {path} as pending"),
        changes=[Change("vocabulary_proposal", len(docs), [d.id for d in docs])],
        llm_calls=len(uncached), llm_model=llm_model,
        est_cost_usd=estimate_cost([len(p) for p in uncached], 0) if uncached else None,
        reversible=True, travels=True, records=[str(path)])
    payload = {"domain": domain, "path": str(path), "classes": classes, "documents": len(docs),
               "source": info["source"], "windows": len(wins), "warnings": warnings,
               "next": f"artmind vocabulary list --domain {shlex.quote(domain)} --status pending"}
    if dry_run:
        _echo_json(with_effect(payload, effect, dry_run=True), compact)
        return
    stems = [d.stem for d in docs]
    by_id = {d.id: d for d in docs}
    candidates, drops = [], {}
    for w, p in zip(wins, prompts):
        answer = sources.ask(llm_model, p)
        found, dropped = propose.candidates_from_answer(answer, classes=classes,
                                                        documents=[by_id[i] for i in w.doc_ids], stems=stems)
        candidates += found
        for k, n in dropped.items():
            drops[k] = drops.get(k, 0) + n
    result = propose.admit(propose.group(candidates, docs), docs, schema, vocab)
    if result.stats["added"] or result.stats["updated"]:
        try:
            model.save(result.vocabulary)
        except model.VocabularyError as exc:
            raise click.ClickException(str(exc)) from exc
    payload.update({"stats": result.stats, "dropped": dict(sorted(drops.items())), "sample": result.sample[:10]})
    _echo_json(with_effect(payload, effect), compact)
```

If `load_schema` in `artmind/temporal.py` raises for a missing schema file instead of returning `{}`, catch that error here and raise `click.ClickException(f"no schema for {domain}")`; check its behaviour first and add a test for it next to the two above.

- [ ] **Step 4: Read the narrator from the vocabulary**

In `artmind/domain_config.py`, at the top of `narrator()` (before `path = config_file(domain)`):

```python
    from artmind.vocabulary import model as vocabulary

    try:
        entry = vocabulary.load(domain).narrator() if is_domain_name(domain) else None
    except vocabulary.VocabularyError as exc:
        raise DomainConfigError(str(exc)) from exc
    if entry is not None:
        seen, aliases = {entry.name.casefold()}, []
        for alias in entry.aliases:
            if alias.casefold() not in seen:
                seen.add(alias.casefold())
                aliases.append(alias)
        return {"entity_class": _class_name(entry.entity_class, str(vocabulary.vocabulary_file(domain))),
                "name": entry.name, "aliases": aliases}
```

and add to its docstring: "The domain vocabulary's narrator entry (spec 2026-12-10 §10.1) wins; the plan config is the fallback for vaults without one."

- [ ] **Step 5: Run to verify pass**

Run: `uv run --group dev pytest test/test_dry_run_vocabulary_propose.py test/test_domain_config_narrator_vocabulary.py test/test_vocabulary_cli.py test/test_identity.py test/test_domain_config.py test/test_cli_guide.py test/test_cli_conventions.py -q`
Expected: PASS. If `test_identity.py` or `test_domain_config.py` do not exist under those names, run `uv run --group dev pytest test -q -k "narrator or domain_config"` instead. A `test_cli_conventions.py` failure names the rule broken; fix the command, not the test.

- [ ] **Step 6: Commit**

```bash
git add artmind/cli.py artmind/domain_config.py test/test_dry_run_vocabulary_propose.py test/test_domain_config_narrator_vocabulary.py test/test_vocabulary_cli.py
git commit -m "feat(vocabulary): propose command; narrator read from the vocabulary"
```

---

### Task 7: Docs, carry-forward and the full suite

**Files:**
- Modify: `CLAUDE.md`, `artmind/skills/artmind-curate/SKILL.md`, `docs/superpowers/plans/2026-12-11-schema-led-extraction-roadmap.md`

- [ ] **Step 1: CLAUDE.md row**

Add a row to the repo-layout table, after the `artmind/identity.py` row:

```markdown
| `artmind/vocabulary/` | The domain vocabulary (spec `docs/superpowers/specs/2026-12-10-extraction-redesign-design.md` §10, plan P3): `<ARTMIND_HOME>/domains/vocabulary/<domain>.yaml` (`paths.DOMAIN_VOCABULARY_DIR`, user data, never seeded), entries `{id, name, class, status accepted\|pending\|rejected, aliases, proposed_aliases, documents, source, disambiguator?, narrator?, merged_ids?, split_from?}` for classes with identity `name`. `forms` (one normaliser, whole-word `occurs`, file-name forms, first name + initial), `model` (load/check/save, atomic; stable `v-` ids), `review` (pure accept/reject/rename/merge/split), `propose` (pure: span check, file-name forms and pronouns dropped, kin words from `insights/aliases.yaml` only ever `proposed_aliases`, ≥ 2 documents or `admit: always` → pending, rejected names not re-proposed), `sources` (staged chunks, else mapped vault notes; windows of `ARTMIND_VOCAB_WINDOW_CHARS`, default 8000; answers cached in `logs/vocabulary-cache/`). CLI `artmind vocabulary propose\|list\|show\|accept\|merge\|rename\|split\|reject` (writes tier 1, not proxied). `domain_config.narrator` reads the vocabulary's narrator entry first. **Window text goes to the configured provider in `propose`.** Staging rekey after a decision and promotion of document-scoped names come with P4's linking. |
```

- [ ] **Step 2: Curate skill line**

In `artmind/skills/artmind-curate/SKILL.md`, in the section that lists curation queues (find it with `grep -n "same-as" artmind/skills/artmind-curate/SKILL.md`), add one bullet:

```markdown
- **Vocabulary review** (domains on schema-led extraction): `artmind vocabulary list --domain D --status pending`, then `accept` (with `--alias` for a kin word such as "Mum" that names this person, `--narrator` for the first-person author), `merge KEEP DROP`, `rename`, `split --alias`, `reject`. Every decision takes `--dryRun` first.
```

- [ ] **Step 3: Roadmap carry-forward**

Add a section to `docs/superpowers/plans/2026-12-11-schema-led-extraction-roadmap.md` after "Carried forward from P2":

```markdown
## Carried forward from P3 (plan, 2026-12-11)

- **P4:** staged observations get the vocabulary entry id they link to; review decisions then rekey staging
  (`merged_ids` → the kept id, `split_from` → re-link the moved alias's mentions), with a dry-run effect naming
  the observations. Promotion (C1c): a document-scoped name seen in a second document becomes a pending entry and
  both documents' entities are rekeyed. Decide whether a dotted child domain reads its own vocabulary file or its
  family's. `ingest sync` / `job-status` report pending names. `canonicalize.named_classes` and
  `retrieve_vocabulary` are replaced by the candidate list (§6.3), which reads `vocabulary.model.classes`.
- **P6:** preprocess `name_corrections`, `insights/aliases.yaml` readers and the mart's kinship lookup read the
  vocabulary's aliases (C11); `aliases.yaml` stays as the shipped kin word list for proposals.
- **P9 (or its own plan):** Curate → Vocabulary pane and the Obsidian plugin notice (§10.4); `vocabulary propose`
  over the whole corpus is the first step of a v2 vault (§12).
```

- [ ] **Step 4: Run the full suite**

Run: `just dev-test`
Expected: all pass (about 7,750 tests; 0 failed). A failure in `test_cli_conventions.py`, `test_cli_guide.py` or `test_plugin_fixtures.py` means a convention the new commands broke; fix the command.

- [ ] **Step 5: Commit**

```bash
git add CLAUDE.md artmind/skills/artmind-curate/SKILL.md docs/superpowers/plans/2026-12-11-schema-led-extraction-roadmap.md
git commit -m "docs: domain vocabulary (P3)"
```

---

## Self-review notes

- Spec §10.1 contract: Task 1 (fields, file, never seeded), Task 6 (narrator). Name corrections and kin readers: deferred to P6 (Scope, Task 7).
- §10.2 proposal and admission: Tasks 3, 4, 6. "One short call per document" is implemented as one call per window, where small documents share a window and a long one gets several; the call count is in the dry run.
- §10.3 review never blocks extraction, tier-1 writes with effect: Tasks 2, 5. Staging rekey: P4 (Scope).
- §10.4 surfaces: CLI here; pane, plugin, sync report later (Task 7).
- C1 (c): admission here; promotion in P4. C11 (b): kin words only propose aliases (Task 3).
