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
SOURCES = ("proposal", "user", "graph", "promotion", "carry-over")
_KEYS = ("id", "name", "class", "status", "aliases", "proposed_aliases", "documents", "source",
         "disambiguator", "narrator", "merged_ids", "split_from", "split_alias", "type")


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
    split_alias: str = ""
    type: str = ""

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
        if self.type:
            out["type"] = self.type
        if self.disambiguator:
            out["disambiguator"] = self.disambiguator
        if self.narrator:
            out["narrator"] = True
        if self.merged_ids:
            out["merged_ids"] = list(self.merged_ids)
        if self.split_from:
            out["split_from"] = self.split_from
        if self.split_alias:
            out["split_alias"] = self.split_alias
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
        return next((e for e in self.entries if e.narrator and e.status == "accepted"), None)

    def new_id(self, entity_class: str, name: str) -> str:
        """`v-` + 8 hex of class and normalised name; a later salt when that id is taken."""
        taken = {e.id for e in self.entries} | {m for e in self.entries for m in e.merged_ids}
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
    from artmind.schema_validate import classes_with_identity

    return sorted(classes_with_identity(schema, "name"))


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
    docs = raw.get("documents", 0)
    if isinstance(docs, bool) or not isinstance(docs, int) or docs < 0:
        raise VocabularyError(f"{source}: entry {raw['id']}: documents must be a count")
    if not isinstance(raw.get("narrator", False), bool):
        raise VocabularyError(f"{source}: entry {raw['id']}: narrator must be true or false")
    if not isinstance(raw.get("type", ""), str):
        raise VocabularyError(f"{source}: entry {raw['id']}: type must be a string")
    if not isinstance(raw.get("split_alias", ""), str):
        raise VocabularyError(f"{source}: entry {raw['id']}: split_alias must be a string")
    return Entry(id=raw["id"].strip(), name=raw["name"].strip(), entity_class=raw["class"].strip(),
                 status=status, aliases=list(raw.get("aliases", [])),
                 proposed_aliases=list(raw.get("proposed_aliases", [])), documents=raw.get("documents", 0),
                 source=src, disambiguator=str(raw.get("disambiguator") or ""),
                 narrator=raw.get("narrator") is True, merged_ids=list(raw.get("merged_ids", [])),
                 split_from=str(raw.get("split_from") or ""), split_alias=raw.get("split_alias", "").strip(),
                 type=" ".join(str(raw.get("type") or "").split()))


def check(vocab: Vocabulary, source: str = "") -> None:
    """Refuse duplicate ids, more than one narrator, and two entries of one class with the same
    normalised name unless their disambiguators differ."""
    source = source or vocab.domain
    ids, names = set(), set()
    merged = {m for e in vocab.entries for m in e.merged_ids}
    for e in vocab.entries:
        if e.id in merged:
            raise VocabularyError(f"{source}: {e.id} is listed as merged away but is still an entry")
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
    entries = data.get("entries") if isinstance(data, dict) else None
    if isinstance(data, dict) and entries is None:
        entries = []
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(entries, list):
        raise VocabularyError(f"{path}: expected format {FORMAT} with an entries list")
    if data.get("domain") != domain:
        raise VocabularyError(f"{path}: domain is {data.get('domain')!r}, expected {domain!r}")
    vocab = Vocabulary(domain, [_entry(raw, str(path)) for raw in entries])
    check(vocab, str(path))
    return vocab


def load_for(domain: str) -> Vocabulary:
    """The vocabulary a domain reads: its own file, else its family root's (`journal` for
    `journal.work`), else empty. The result's `domain` is the domain whose file was read, so
    `save` writes it back to that file; a family root's entries are never copied into a child's file."""
    if vocabulary_file(domain).is_file():
        return load(domain)
    root = domain.split(".")[0]
    if root != domain and vocabulary_file(root).is_file():
        return load(root)
    return Vocabulary(domain, [])


def alias_conflicts(vocab: Vocabulary) -> list[str]:
    """One line for each alias of a live entry equal (normalised) to another live entry's name
    of the same class: a mention of that name would be claimed by two entries."""
    out = []
    live = [e for e in vocab.entries if e.status != "rejected"]
    for e in live:
        for alias in e.aliases:
            form = normalise(alias)
            for other in live:
                if other.id != e.id and other.entity_class == e.entity_class and normalise(other.name) == form:
                    out.append(f"{e.id} {e.name}: alias {alias!r} is the name of {other.id} {other.name}")
    return out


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
