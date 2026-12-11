"""Inputs to `vocabulary propose`: the domain's documents, the windows sent to the model, the
prompt, and the answer cache (`logs/vocabulary-cache/<sha>.json`, private, never pruned). The
window text goes to the configured provider (spec 2026-12-10 §10.2)."""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import tempfile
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


_KEY_TAIL = re.compile(r"[0-9a-f]{12}")


def _stem(folder: str) -> str:
    head, sep, tail = folder.rpartition("~")
    return head if sep and head and _KEY_TAIL.fullmatch(tail) else folder


def _staged(domain: str) -> tuple[dict[str, Document], dict[str, str], int]:
    """`{folder: Document}` for the domain's staging folders, `{folder: source_path}` where
    `document.json` records one, and the number of unreadable `chunks.json` files. Table
    folders are skipped: their rows are not prose."""
    docs: dict[str, Document] = {}
    source_of: dict[str, str] = {}
    unreadable = 0
    for f in sorted((Path(paths.KG_DIR) / domain).glob("*/chunks.json")):
        folder = f.parent.name
        try:
            meta = json.loads((f.parent / "document.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
        if not isinstance(meta, dict):
            meta = {}
        if meta.get("source_kind") == "table":
            continue
        try:
            chunks = json.loads(f.read_text(encoding="utf-8"))
            if not isinstance(chunks, list):
                raise ValueError("chunks.json is not a list")
        except (OSError, ValueError):
            unreadable += 1
            continue
        text = "\n\n".join(str(c.get("text") or "") for c in chunks if isinstance(c, dict))
        if not text.strip():
            continue
        docs[folder] = Document(folder, _stem(folder), text)
        if meta.get("source_path"):
            source_of[folder] = str(meta["source_path"])
    return docs, source_of, unreadable


def _vault_relative(src: str, root: Path) -> str:
    """`src` as a vault-relative POSIX path when it is an absolute path inside the vault."""
    p = Path(src)
    if not p.is_absolute():
        return src
    for base in (root, root.resolve()):
        for cand in (p, p.resolve()):
            try:
                return cand.relative_to(base).as_posix()
            except ValueError:
                pass
    return src


def documents(domain: str, *, match: str | None = None) -> tuple[list[Document], dict]:
    """One document per mapped file the ingest walk yields for `domain`: its staged text when
    a staging folder exists for it, else the note's own text, else (a supported non-markdown
    file with no staging) counted `unconverted`. Staging folders no mapped file claims are
    included too. Nothing under `.artmind/` or a folder `ingest` never walks.

    A document's `id` is its vault path when it has one, else its staging folder name; `match`
    filters on that id. `unconverted` and `unreadable` count the whole domain, not the `match`
    subset."""
    from artmind import manifest
    from artmind.document_identity import document_key
    from artmind.ingest import _parse_md_frontmatter, collect_ingest_files

    staged, source_of, unreadable = _staged(domain)
    claimed: set[str] = set()
    staged_ids: set[str] = set()
    out: list[Document] = []
    info = {"staged": 0, "vault": 0, "unconverted": 0, "unreadable": unreadable}
    root = getattr(paths, "ARTMIND_VAULT_DIR", None)
    if root:
        root = Path(root)
        m = manifest.load(root)
        source_of = {folder: _vault_relative(src, root) for folder, src in source_of.items()}
        by_source = {src: folder for folder, src in source_of.items()}
        for f in collect_ingest_files(root):
            rel = f.relative_to(root).as_posix()
            if not m.should_ingest(rel) or m.domain_for(rel) != domain:
                continue
            bare = Path(rel).stem
            folder = next((c for c in (by_source.get(rel), document_key(rel), document_key(rel, full=True), bare)
                           if c in staged and c not in claimed
                           and (c != bare or source_of.get(c, rel) == rel)), None)
            if folder:
                claimed.add(folder)
                staged_ids.add(rel)
                out.append(Document(rel, staged[folder].stem, staged[folder].text))
                info["staged"] += 1
            elif f.suffix.lower() == ".md":
                _, body = _parse_md_frontmatter(f.read_text(encoding="utf-8", errors="replace"))
                if body.strip():
                    out.append(Document(rel, f.stem, body))
                    info["vault"] += 1
            else:
                info["unconverted"] += 1
    for folder, doc in staged.items():
        if folder not in claimed:
            staged_ids.add(folder)
            out.append(doc)
            info["staged"] += 1
    if match:
        keep = [d for d in out if fnmatch.fnmatch(d.id, match)]
        info["staged"] = sum(1 for d in keep if d.id in staged_ids)
        info["vault"] = len(keep) - info["staged"]
        out = keep
    return out, info


@dataclass
class Window:
    doc_ids: list[str] = field(default_factory=list)
    parts: list[str] = field(default_factory=list)

    @property
    def body(self) -> str:
        return "\n\n".join(self.parts)


def _cut_point(para: str, size: int) -> int:
    """Where to cut `para` so the first piece is at most `size`: the last newline, else the last
    space that does not sit between two capitalised words (a name), else any last space, else
    a hard cut at `size`."""
    nl = para.rfind("\n", 1, size + 1)
    if nl > 0:
        return nl
    fallback = 0
    for i in range(min(size, len(para) - 1), 0, -1):
        if para[i] != " ":
            continue
        fallback = fallback or i
        before = para[:i].split(" ")[-1]
        after = para[i + 1:].split(" ", 1)[0]
        if not (before[:1].isupper() and after[:1].isupper()):
            return i
    return fallback or size


def _pieces(text: str, size: int) -> list[str]:
    if len(text) <= size:
        return [text]
    pieces, cur = [], ""
    for para in text.split("\n\n"):
        while len(para) > size:
            if cur:
                pieces.append(cur)
                cur = ""
            cut = _cut_point(para, size)
            pieces.append(para[:cut])
            para = para[cut:].lstrip(" \n")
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
        text = d.text.replace("\r\n", "\n").replace("\r", "\n")
        if not text.strip():
            continue
        pieces = _pieces(text, size)
        if len(pieces) > 1:
            if cur.doc_ids:
                out.append(cur)
                cur = Window()
            out.extend(Window([d.id], [p]) for p in pieces)
            continue
        if cur.doc_ids and len(cur.body) + 2 + len(text) > size:
            out.append(cur)
            cur = Window()
        cur.doc_ids.append(d.id)
        cur.parts.append(text)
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


def _read_cache(f: Path) -> dict | None:
    try:
        answer = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return answer if isinstance(answer, dict) and isinstance(answer.get("things"), list) else None


def is_cached(model: str, text: str) -> bool:
    return _read_cache(_cache_file(model, text)) is not None


def _call(model: str, text: str) -> str:
    from artmind.extraction import call_llm

    return call_llm(model, text, call_type="vocabulary")


def ask(model: str, text: str) -> dict:
    """The model's answer, cached. Only a complete answer that parses to a dict with a `things`
    list is cached; a cut-off or malformed one returns `{}` and is asked again next time."""
    from artmind.extraction import parse_json_response
    from artmind.llm_providers import TruncatedText

    f = _cache_file(model, text)
    cached = _read_cache(f)
    if cached is not None:
        return cached
    raw = _call(model, text)
    if isinstance(raw, TruncatedText):
        return {}
    answer = parse_json_response(raw)
    if not isinstance(answer, dict) or not isinstance(answer.get("things"), list):
        return {}
    f.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=f.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(answer, fh, ensure_ascii=False)
        os.replace(tmp, f)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return answer
