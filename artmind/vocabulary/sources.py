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
    """Markdown notes the manifest maps to `domain`; other supported files are `unconverted`
    (their text exists only after conversion). Nothing under `.artmind/` or a folder `ingest`
    never ingests."""
    from artmind import manifest
    from artmind.ingest import NEVER_INGESTED, SUPPORTED_SUFFIXES, _parse_md_frontmatter

    root = getattr(paths, "ARTMIND_VAULT_DIR", None)
    if not root:
        return [], 0
    root = Path(root)
    m = manifest.load(root)
    docs, unconverted = [], 0
    for f in sorted(p for p in root.rglob("*") if p.is_file()):
        parts = f.relative_to(root).parts
        if ".artmind" in parts or any(p in NEVER_INGESTED for p in parts):
            continue
        rel = f.relative_to(root).as_posix()
        if not m.should_ingest(rel) or m.domain_for(rel) != domain:
            continue
        suffix = f.suffix.lower()
        if suffix != ".md":
            if suffix in SUPPORTED_SUFFIXES:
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
