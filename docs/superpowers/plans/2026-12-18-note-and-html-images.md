# Images in notes and html pages: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Describe images embedded in vault markdown notes and in html pages, through one
content-addressed description cache, so no image content is described twice.

**Spec:** `docs/superpowers/specs/2026-12-18-note-and-html-images-design.md`.

**Architecture:** A new `artmind/image_descriptions.py` caches each image description by sha256
of the image bytes; every image path (standalone image, docling exports, note embeds, html)
describes through it. A pure `artmind/note_images.py` finds, resolves and splices note embeds.
A note's extraction body is the note body with its resolved embeds replaced by `> [!image]`
callouts, computed from the cache wherever the note body is read for extraction. The note's
version hash covers the body plus the sorted image shas. The vault `.md` is never written.

**Tech stack:** Python 3.14, Click, pytest (hermetic: no LLM, no Neo4j), docling HTML backend,
PIL for synthetic test images.

**Rules for the implementer:**
- The test suite is `test/` (singular). Run with `uv run --group dev pytest test/<file> -v`.
- Edit with the Edit tool, never `sed -i`. Never `git add -A`; add the paths you changed.
- Never put a real vault's text or images in tests: synthetic PNGs only (`PIL.Image.new`).
- Commit message trailer: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Verified facts this plan relies on (2026-12-18)

- `docling` 2.159.1 `HTMLBackendOptions` has `fetch_images`, `enable_local_fetch`,
  `enable_remote_fetch`, `source_uri`. With `fetch_images=True, enable_local_fetch=True,
  enable_remote_fetch=False, source_uri=<page path>`: a `src` relative to the page and at or below
  its folder is loaded; an absolute path is refused ("Absolute paths are not allowed"); `../x.png`
  is refused ("Path traversal blocked"); a remote `src` is refused with no socket opened; a `data:`
  URI is loaded. `save_as_markdown(..., image_mode=REFERENCED)` writes each loaded picture to
  `<md stem>_artifacts/image_<n>_<hash>.png` and links it. **This narrows the spec's "local files
  inside the vault" to "local files at or below the page's own folder"**: record it in the docs.
- `extract_kg` re-reads the note (`md_file`) and re-splits the chunk cache when the cache's
  `_body_sha256` does not match `current_body` (`ingest.py` ~4917). So the spliced body must be
  what `extract_kg` computes too, not only what `_ingest_vault_native` persists.
- `ingest._describe_images` (`ingest.py` ~877) is the one describer of docling exports and of
  `_convert_image_direct`; its `describe_one` calls `_describe_image(image, model)`. Tests patch
  `ing._describe_image`.
- `test/test_describe_image.py`'s `images` fixture writes `b"x"` to all six images: with a
  content cache they would share one description, so that fixture must write distinct bytes.
- `cli_conventions.EFFECT_KINDS` must list every `Change` kind.
- `vault.GITIGNORE_BLOCK` is at `v7`; `test/test_vault_doctor.py` asserts "this artmind writes v7".

## File map

| File | Change |
|---|---|
| `artmind/image_descriptions.py` | **new**: the cache (`cache_dir`, `lookup`, `describe`, `IMAGE_PROMPT_VERSION`) |
| `artmind/note_images.py` | **new, pure**: `Embed`, `find_embeds`, `resolve`, `resolve_all`, `indexed_body`, `content_sha256` |
| `artmind/note_view.py` | **new**: `NoteView` + `note_view(body, note_path)`: the one place a note's images, hash and extraction body are decided (reads schema switch, env, cache) |
| `artmind/ingest.py` | `_describe_images` through the cache; `NotePlan.images` / `images_retry`; `plan_vault_native` hash; `_ingest_vault_native` splice + stats + `images_failed`; `extract_kg`, `ingest_to_kg`, `_build_file_result_from_db` read the extraction body; html passes `images=` |
| `artmind/document_identity.py` | `decide_version(..., content_sha256=None)` |
| `artmind/html_convert.py` | `convert_html(source, md_file, *, images=True)` |
| `artmind/schema_validate.py` | `describe_note_images(schema)`, `domain_describe_note_images(domain)`, validation |
| `artmind/ingest_plan.py` | uncached images in a note's `llm_calls`, `images` per entry, `image_description` change |
| `artmind/cli_conventions.py` | `"image_description"` in `EFFECT_KINDS` |
| `artmind/cli.py` | `ingest sync` JSON `images` block |
| `artmind/vault_resolve.py`, `artmind/reindex.py` | note hash via `note_view` |
| `artmind/vault.py` | `GITIGNORE_BLOCK` v8 ignores `.artmind/data/image_descriptions/` |
| `test/conftest.py` | autouse: image description cache in `tmp_path` |
| tests | `test_image_descriptions.py`, `test_note_images.py`, `test_note_view.py`, `test_note_image_ingest.py`, `test_html_images.py`; edits to `test_describe_image.py`, `test_dry_run_ingest_sync.py`, `test_vault_doctor.py`, `test_schema_validate*.py` |
| docs | `CLAUDE.md` row, `docs/INSTALL.md` Images section, `docs/ingestion-paths.md`, study spec "Known gaps" |

---

### Task 1: The description cache

**Files:**
- Create: `artmind/image_descriptions.py`
- Modify: `artmind/ingest.py` (`_describe_images.describe_one`)
- Modify: `test/conftest.py`, `test/test_describe_image.py` (fixture bytes)
- Test: `test/test_image_descriptions.py`

- [ ] **Step 1: Write the failing tests**

```python
# test/test_image_descriptions.py
"""The image description cache: one description per image content (spec 2026-12-18 §1)."""
import json

import pytest

import artmind.ingest as ing
from artmind import image_descriptions as idesc


@pytest.fixture
def calls(monkeypatch):
    seen: list[str] = []

    def describe(image, model):
        seen.append(image.name)
        return f"a picture ({model})"

    monkeypatch.setattr(ing, "_describe_image", describe)
    return seen


def _img(path, colour="white"):
    from PIL import Image

    Image.new("RGB", (6, 6), colour).save(path)
    return path


def test_the_same_bytes_under_two_names_make_one_call(tmp_path, calls):
    a = _img(tmp_path / "a.png")
    b = tmp_path / "b.png"
    b.write_bytes(a.read_bytes())

    assert idesc.describe(a, "m") == "a picture (m)"
    assert idesc.describe(b, "m") == "a picture (m)"
    assert calls == ["a.png"]


def test_a_model_change_makes_a_new_call(tmp_path, calls):
    a = _img(tmp_path / "a.png")
    idesc.describe(a, "m1")
    assert idesc.describe(a, "m2") == "a picture (m2)"
    assert calls == ["a.png", "a.png"]


def test_a_prompt_version_change_makes_a_new_call(tmp_path, calls, monkeypatch):
    a = _img(tmp_path / "a.png")
    idesc.describe(a, "m")
    monkeypatch.setattr(idesc, "IMAGE_PROMPT_VERSION", idesc.IMAGE_PROMPT_VERSION + 1)
    idesc.describe(a, "m")
    assert len(calls) == 2


def test_a_failed_call_stores_nothing(tmp_path, monkeypatch):
    a = _img(tmp_path / "a.png")
    monkeypatch.setattr(ing, "_describe_image", lambda image, model: None)
    assert idesc.describe(a, "m") is None
    assert list(idesc.cache_dir().glob("*.json")) == []


def test_lookup_reads_the_cache_and_never_calls(tmp_path, calls, monkeypatch):
    a = _img(tmp_path / "a.png")
    sha = idesc.image_sha(a)
    assert idesc.lookup(sha, "m") is None
    idesc.describe(a, "m")
    monkeypatch.setattr(ing, "_describe_image", lambda *x: pytest.fail("lookup must not call"))
    assert idesc.lookup(sha, "m") == "a picture (m)"
    assert idesc.lookup(sha, "other") is None


def test_the_cache_lives_under_the_data_dir(tmp_path, calls, monkeypatch):
    import paths

    monkeypatch.undo()  # drop conftest's tmp cache dir for this one test
    monkeypatch.setattr(paths, "ARTMIND_DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(ing, "_describe_image", lambda image, model: "d")
    a = _img(tmp_path / "a.png")
    idesc.describe(a, "m")
    [entry] = (tmp_path / "data" / "image_descriptions").glob("*.json")
    stored = json.loads(entry.read_text())
    assert stored["description"] == "d" and stored["model"] == "m"
    assert stored["prompt_version"] == idesc.IMAGE_PROMPT_VERSION and stored["described_at"]
```

Note: `monkeypatch.undo()` in the last test also undoes the conftest autouse patch; that is
intended (it checks the real location).

- [ ] **Step 2: Run to see them fail**

Run: `uv run --group dev pytest test/test_image_descriptions.py -v`
Expected: FAIL, `ImportError: cannot import name 'image_descriptions'`.

- [ ] **Step 3: Write the module**

```python
# artmind/image_descriptions.py
"""One description per image content (spec docs/superpowers/specs/2026-12-18-note-and-html-images-design.md §1).

Every image path describes through `describe`: a standalone image, docling's exported pictures,
images embedded in vault notes and html pages. The answer is cached by the sha256 of the image
bytes at `<data dir>/image_descriptions/<sha>.json`, so the same picture in several notes, or in a
note and as its own document, costs one image-model call. The cache is private (it holds what the
pictures show), machine-local and gitignored (`vault.GITIGNORE_BLOCK`). A failed call stores
nothing, so the next run asks again."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

#: Bumped when `ingest._DESCRIBE_PROMPTS` change: every cached answer is then asked again.
IMAGE_PROMPT_VERSION = 1


def cache_dir() -> Path:
    import paths

    return Path(paths.ARTMIND_DATA_DIR) / "image_descriptions"


def image_sha(image: Path) -> str:
    return hashlib.sha256(Path(image).read_bytes()).hexdigest()


def lookup(sha: str, model: str) -> str | None:
    """The cached description of the image with content `sha` by `model`, else None. Never calls."""
    try:
        entry = json.loads((cache_dir() / f"{sha}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(entry, dict):
        return None
    if entry.get("model") != model or entry.get("prompt_version") != IMAGE_PROMPT_VERSION:
        return None
    description = entry.get("description")
    return description if isinstance(description, str) and description.strip() else None


def _store(sha: str, model: str, description: str) -> None:
    folder = cache_dir()
    folder.mkdir(parents=True, exist_ok=True)
    entry = {
        "description": description, "model": model, "prompt_version": IMAGE_PROMPT_VERSION,
        "described_at": datetime.now(timezone.utc).isoformat(),
    }
    fd, tmp = tempfile.mkstemp(dir=folder, suffix=".artmind-tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(entry, f, ensure_ascii=False)
    os.replace(tmp, folder / f"{sha}.json")


def describe(image: Path, model: str) -> str | None:
    """`image`'s description by `model`: from the cache, else one call (`ingest._describe_image`,
    its prompts and retries), stored when it gave an answer."""
    sha = image_sha(image)
    cached = lookup(sha, model)
    if cached is not None:
        return cached
    from artmind import ingest

    description = ingest._describe_image(Path(image), model)
    if description and description.strip():
        _store(sha, model, description)
        return description
    return None
```

- [ ] **Step 4: Route docling exports and standalone images through it**

In `artmind/ingest.py`, `_describe_images.describe_one`, replace

```python
            description = _describe_image(image, image_model)
```

with

```python
            from artmind import image_descriptions

            description = image_descriptions.describe(image, image_model)
```

(`<image>_desc.md` is still written from it, unchanged.)

- [ ] **Step 5: Keep tests off the real data dir, and give fixture images distinct bytes**

Append to `test/conftest.py`:

```python
@pytest.fixture(autouse=True)
def _image_description_cache(tmp_path, monkeypatch):
    """The image description cache (artmind/image_descriptions.py) per test, never the real data dir."""
    import artmind.image_descriptions as idesc

    folder = tmp_path / "_image_descriptions"
    monkeypatch.setattr(idesc, "cache_dir", lambda: folder)
```

In `test/test_describe_image.py`, the `images` fixture: replace `p.write_bytes(b"x")` with
`p.write_bytes(f"x{n}".encode())` (six distinct contents; otherwise the cache answers five of the
six and the worker and order tests count one call).

- [ ] **Step 6: Run the new tests and the image tests**

Run: `uv run --group dev pytest test/test_image_descriptions.py test/test_describe_image.py test/test_image_conversion_paths.py test/test_ingest_binary_derived.py test/test_ingest_conversion.py -v`
Expected: PASS. If a test in these files counts calls over images with identical bytes, give them
distinct bytes (`Image.new(..., colour)` with different colours) — do not weaken the assertion.

- [ ] **Step 7: Commit**

```bash
git add artmind/image_descriptions.py artmind/ingest.py test/conftest.py test/test_image_descriptions.py test/test_describe_image.py
git commit -m "feat(ingest): one image description per image content, cached by sha"
```

---

### Task 2: Finding, resolving and splicing note embeds (pure)

**Files:**
- Create: `artmind/note_images.py`
- Test: `test/test_note_images.py`

- [ ] **Step 1: Write the failing tests**

```python
# test/test_note_images.py
"""note_images: embeds in a vault note, resolved inside the vault, spliced (spec 2026-12-18 §1)."""
import pytest

from artmind import note_images as ni


@pytest.fixture
def vault(tmp_path):
    v = tmp_path / "vault"
    (v / "notes" / "img").mkdir(parents=True)
    (v / "assets").mkdir()
    (v / "notes" / "img" / "a.png").write_bytes(b"A")
    (v / "assets" / "b.png").write_bytes(b"B")
    (v / "assets" / "x y.jpg").write_bytes(b"XY")
    (v / "notes" / "note.md").write_text("x")
    return v


def _targets(body):
    return [e.target for e in ni.find_embeds(body)]


def test_every_embed_form_is_found():
    body = "![[a.png]] ![[a.png|300]] ![[img/a.png]] ![alt](img/a.png) ![s](x%20y.jpg) ![[b.png#c]]"
    assert _targets(body) == ["a.png", "a.png", "img/a.png", "img/a.png", "x y.jpg", "b.png"]


def test_remote_svg_pdf_and_other_embeds_are_not_found():
    body = "![r](https://example.com/a.png) ![d](data:image/png;base64,AAA) ![[d.svg]] ![[doc.pdf]] ![[talk.mp3]] [[a.png]]"
    assert _targets(body) == []


def test_resolution_order_note_relative_then_vault_root_then_unique_basename(vault):
    note = vault / "notes" / "note.md"
    assert ni.resolve("img/a.png", note, vault) == vault / "notes" / "img" / "a.png"
    assert ni.resolve("assets/b.png", note, vault) == vault / "assets" / "b.png"
    assert ni.resolve("b.png", note, vault) == vault / "assets" / "b.png"


def test_an_ambiguous_basename_is_unresolved(vault):
    (vault / "notes" / "b.png").write_bytes(b"B2")
    (vault / "other").mkdir()
    (vault / "other" / "b.png").write_bytes(b"B3")
    note = vault / "notes" / "img" / "deep.md"
    assert ni.resolve("b.png", note, vault) is None


def test_outside_the_vault_missing_and_hidden_folders_are_unresolved(vault, tmp_path):
    (tmp_path / "outside.png").write_bytes(b"O")
    (vault / ".artmind").mkdir()
    (vault / ".artmind" / "c.png").write_bytes(b"C")
    note = vault / "notes" / "note.md"
    assert ni.resolve("../../outside.png", note, vault) is None
    assert ni.resolve("missing.png", note, vault) is None
    assert ni.resolve("c.png", note, vault) is None


def test_splicing_replaces_each_resolved_embed_with_a_callout(vault):
    note = vault / "notes" / "note.md"
    body = "Before ![[img/a.png|200]] after.\n\n![[missing.png]]\n"
    resolved = ni.resolve_all(body, note, vault)
    out = ni.indexed_body(body, resolved, lambda path: f"{path.name} line 1\nline 2")
    assert out == (
        "Before\n\n> [!image] a.png\n> a.png line 1\n> line 2\n\nafter.\n\n![[missing.png]]\n"
    )


def test_one_description_per_image_even_when_embedded_twice(vault):
    note = vault / "notes" / "note.md"
    body = "![[img/a.png]]\n\n![x](img/a.png)\n"
    seen = []
    ni.indexed_body(body, ni.resolve_all(body, note, vault), lambda p: seen.append(p) or "d")
    assert seen == [vault / "notes" / "img" / "a.png"]


def test_a_failed_description_keeps_the_embed(vault):
    note = vault / "notes" / "note.md"
    body = "![[img/a.png]]\n"
    assert ni.indexed_body(body, ni.resolve_all(body, note, vault), lambda p: None) == body


def test_splicing_is_deterministic_and_a_body_without_embeds_is_byte_identical(vault):
    note = vault / "notes" / "note.md"
    body = "# Title\n\nNo pictures here.  \n"
    assert ni.indexed_body(body, ni.resolve_all(body, note, vault), lambda p: "d") == body
    pic = "![[img/a.png]]\n"
    r = ni.resolve_all(pic, note, vault)
    assert ni.indexed_body(pic, r, lambda p: "d") == ni.indexed_body(pic, r, lambda p: "d")


def test_content_sha_is_the_plain_body_hash_without_images():
    from artmind.document_identity import compute_content_sha256

    assert ni.content_sha256("body", []) == compute_content_sha256("body")
    assert ni.content_sha256("body", ["b", "a"]) == ni.content_sha256("body", ["a", "b", "a"])
    assert ni.content_sha256("body", ["a"]) != ni.content_sha256("body", ["c"])
```

- [ ] **Step 2: Run to see them fail**

Run: `uv run --group dev pytest test/test_note_images.py -v`
Expected: FAIL, `ImportError`.

- [ ] **Step 3: Write the module**

```python
# artmind/note_images.py
"""Images embedded in a vault note (spec docs/superpowers/specs/2026-12-18-note-and-html-images-design.md §1).

Pure: reads paths and bytes it is handed, never calls a model, never writes. `find_embeds` finds
`![[x.png]]`, `![[x.png|300]]`, `![[x.png#h]]` and `![alt](x.png)` (percent-decoded) whose suffix is
a standalone image (`ingest.STANDALONE_IMAGE_SUFFIXES`); remote and `data:` links, svg, pdf and
audio are never embeds here. `resolve` tries the path relative to the note, then to the vault root,
then a basename unique in the vault; a path outside the vault, in a hidden folder or missing gives
None. `indexed_body` replaces each resolved embed by a `> [!image] <name>` callout carrying the
description, one `describe` call per image file; an embed with no description stays as written."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import unquote

from artmind.document_identity import compute_content_sha256

_WIKI = re.compile(r"!\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")
_MD = re.compile(r"!\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
#: Folders never searched for an image: artmind's own, git's, and app config.
_SKIP_DIRS = frozenset({".artmind", ".git", ".obsidian", ".claude", ".opencode", ".pi", ".trash"})


def _suffixes() -> frozenset[str]:
    from artmind.ingest import STANDALONE_IMAGE_SUFFIXES

    return STANDALONE_IMAGE_SUFFIXES


@dataclass(frozen=True)
class Embed:
    start: int
    end: int
    target: str


def find_embeds(body: str) -> list[Embed]:
    found: list[Embed] = []
    suffixes = _suffixes()
    for rx, decode in ((_WIKI, False), (_MD, True)):
        for m in rx.finditer(body):
            target = m.group(1).strip()
            if decode:
                target = unquote(target)
            if "://" in target or target.startswith("data:"):
                continue
            if Path(target).suffix.lower() not in suffixes:
                continue
            found.append(Embed(m.start(), m.end(), target))
    return sorted(found, key=lambda e: e.start)


def _inside(path: Path, vault_root: Path) -> bool:
    try:
        rel = path.resolve().relative_to(vault_root.resolve())
    except (OSError, ValueError):
        return False
    return not any(part in _SKIP_DIRS for part in rel.parts)


def _by_basename(name: str, vault_root: Path) -> list[Path]:
    hits = []
    for p in vault_root.rglob(name):
        if p.is_file() and _inside(p, vault_root):
            hits.append(p)
    return hits


def resolve(target: str, note_path: Path, vault_root: Path) -> Path | None:
    for candidate in (Path(note_path).parent / target, Path(vault_root) / target):
        if candidate.is_file() and _inside(candidate, vault_root):
            return candidate.resolve()
    hits = _by_basename(Path(target).name, Path(vault_root))
    return hits[0].resolve() if len(hits) == 1 else None


def resolve_all(body: str, note_path: Path, vault_root: Path) -> dict[str, Path | None]:
    """Each distinct embed target in `body` → its file, or None."""
    out: dict[str, Path | None] = {}
    for e in find_embeds(body):
        if e.target not in out:
            out[e.target] = resolve(e.target, note_path, vault_root)
    return out


def _callout(name: str, description: str) -> str:
    lines = [f"> {line}" if line.strip() else ">" for line in description.strip().splitlines()]
    return f"\n\n> [!image] {name}\n" + "\n".join(lines) + "\n\n"


def indexed_body(
    body: str, resolved: dict[str, Path | None], describe: Callable[[Path], str | None],
) -> str:
    descriptions: dict[Path, str | None] = {}
    pieces: list[str] = []
    last = 0
    for e in find_embeds(body):
        path = resolved.get(e.target)
        if path is None:
            continue
        if path not in descriptions:
            descriptions[path] = describe(path)
        description = descriptions[path]
        if not description or not description.strip():
            continue
        before = body[last:e.start].rstrip(" \t")
        pieces.append(before.rstrip("\n") if before.endswith("\n") or not before else before)
        pieces.append(_callout(path.name, description))
        last = e.end
        while last < len(body) and body[last] in " \t\n":
            last += 1
    if not pieces:
        return body
    pieces.append(body[last:])
    return "".join(pieces)


def content_sha256(body: str, image_shas) -> str:
    """The note's version hash: the plain body hash when it has no image, else body + sorted shas."""
    shas = sorted(set(image_shas))
    if not shas:
        return compute_content_sha256(body)
    joined = body + "\n\0artmind-images:" + ",".join(shas)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()
```

Check `test_splicing_replaces_each_resolved_embed_with_a_callout` by hand against `indexed_body`:
"Before " → rstrip → "Before"; callout; skip " " after the embed; rest "after.\n\n![[missing.png]]\n".
If the expected string and the output differ only in whitespace, fix the code, not the test: the
callout must stand on its own lines with one blank line before and after.

- [ ] **Step 4: Run the tests**

Run: `uv run --group dev pytest test/test_note_images.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add artmind/note_images.py test/test_note_images.py
git commit -m "feat(ingest): find, resolve and splice images embedded in vault notes"
```

---

### Task 3: The schema switch `describe_note_images`

**Files:**
- Modify: `artmind/schema_validate.py` (after `domain_graph_extraction`, and in `_validate_schema_checks`)
- Test: add to `test/test_note_view.py` (created here, grown in Task 4)

- [ ] **Step 1: Write the failing tests**

```python
# test/test_note_view.py
"""The schema switch and a note's view: images, hash and extraction body (spec 2026-12-18 §2-§3)."""
import yaml

from artmind import schema_validate as sv


def test_describe_note_images_defaults_to_true():
    assert sv.describe_note_images({}) is True
    assert sv.describe_note_images({"describe_note_images": False}) is False


def test_a_dotted_child_does_not_inherit(tmp_path, monkeypatch):
    monkeypatch.setattr(sv, "DOMAIN_SCHEMAS_DIR", tmp_path)
    (tmp_path / "work_schema.yaml").write_text(yaml.safe_dump({"describe_note_images": False}))
    assert sv.domain_describe_note_images("work") is False
    assert sv.domain_describe_note_images("work.child") is True


def test_validation_rejects_a_non_boolean():
    errors = sv._validate_schema_checks({"describe_note_images": "yes"}, {}, "s")
    assert any("describe_note_images: must be true or false" in e for e in errors)
```

- [ ] **Step 2: Run to see them fail**

Run: `uv run --group dev pytest test/test_note_view.py -v`
Expected: FAIL, `AttributeError: ... describe_note_images`.

- [ ] **Step 3: Implement**

In `artmind/schema_validate.py`, after `domain_graph_extraction`:

```python
def describe_note_images(schema: dict | None) -> bool:
    """False only for a schema that says `describe_note_images: false`: images embedded in its
    notes and html pages are then left as written (spec 2026-12-18 §3). The one reader of the key."""
    return (schema or {}).get("describe_note_images", True) is not False


def domain_describe_note_images(domain: str) -> bool:
    """`describe_note_images` for `domain`'s own schema file. A dotted child does not inherit it;
    a missing or unreadable schema describes."""
    path = Path(DOMAIN_SCHEMAS_DIR) / f"{domain}_schema.yaml"
    try:
        schema = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return True
    return describe_note_images(schema if isinstance(schema, dict) else {})
```

In `_validate_schema_checks`, right after the `graph_extraction` check:

```python
    if "describe_note_images" in schema and not isinstance(schema["describe_note_images"], bool):
        errors.append(f"{label}.describe_note_images: must be true or false, "
                      f"not {schema['describe_note_images']!r}")
```

- [ ] **Step 4: Run the tests**

Run: `uv run --group dev pytest test/test_note_view.py test/test_schema_validate.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add artmind/schema_validate.py test/test_note_view.py
git commit -m "feat(schema): describe_note_images switch, default on"
```

---

### Task 4: A note's view: images, hash and extraction body

One function decides, for a vault note's body, which images it embeds, its version hash and the
body extraction reads. Every reader of a note's hash or extraction body goes through it, so they
can never disagree (the chunk-cache check in `extract_kg` depends on that).

**Files:**
- Create: `artmind/note_view.py`
- Test: `test/test_note_view.py` (append)

- [ ] **Step 1: Write the failing tests (append to `test/test_note_view.py`)**

```python
import pytest

import artmind.ingest as ing
from artmind import image_descriptions as idesc
from artmind import note_view as nv
from artmind.document_identity import compute_content_sha256


@pytest.fixture
def note(tmp_path, monkeypatch):
    v = tmp_path / "vault"
    (v / "notes").mkdir(parents=True)
    from PIL import Image

    Image.new("RGB", (5, 5), "red").save(v / "notes" / "pic.png")
    n = v / "notes" / "n.md"
    n.write_text("x")
    monkeypatch.setattr(nv, "_vault_root", lambda: v)
    monkeypatch.setattr(nv, "_switch_on", lambda domain: True)
    monkeypatch.setenv("ARTMIND_IMAGE_MODEL", "vision")
    return n


def test_a_note_without_images_keeps_the_plain_hash(note):
    view = nv.note_view("Just text.\n", note, "general")
    assert view.content_sha256 == compute_content_sha256("Just text.\n")
    assert view.images == () and view.uncached == ()


def test_an_image_enters_the_hash_and_is_uncached_until_described(note, monkeypatch):
    view = nv.note_view("![[pic.png]]\n", note, "general")
    assert view.content_sha256 != compute_content_sha256("![[pic.png]]\n")
    assert len(view.images) == 1 and view.uncached == view.images
    assert view.extraction_body() == "![[pic.png]]\n", "cache only: nothing described yet"

    monkeypatch.setattr(ing, "_describe_image", lambda image, model: "A red square.")
    body, stats = view.describe()
    assert "> [!image] pic.png\n> A red square." in body
    assert stats == {"embeds": 1, "described": 1, "cached": 0, "failed": 0, "unresolved": 0}
    again = nv.note_view("![[pic.png]]\n", note, "general")
    assert again.uncached == () and again.extraction_body() == body


def test_a_changed_image_changes_the_hash(note):
    before = nv.note_view("![[pic.png]]\n", note, "general").content_sha256
    from PIL import Image

    Image.new("RGB", (5, 5), "blue").save(note.parent / "pic.png")
    assert nv.note_view("![[pic.png]]\n", note, "general").content_sha256 != before


def test_a_deleted_image_changes_the_hash_and_the_embed_stays(note):
    before = nv.note_view("![[pic.png]]\n", note, "general").content_sha256
    (note.parent / "pic.png").unlink()
    view = nv.note_view("![[pic.png]]\n", note, "general")
    assert view.content_sha256 != before
    assert view.extraction_body() == "![[pic.png]]\n"
    assert view.describe()[1]["unresolved"] == 1


def test_a_failed_description_is_reported_and_keeps_the_embed(note, monkeypatch):
    monkeypatch.setattr(ing, "_describe_image", lambda image, model: None)
    body, stats = nv.note_view("![[pic.png]]\n", note, "general").describe()
    assert body == "![[pic.png]]\n" and stats["failed"] == 1


def test_switch_off_or_no_model_is_the_plain_note(note, monkeypatch):
    monkeypatch.setattr(nv, "_switch_on", lambda domain: False)
    view = nv.note_view("![[pic.png]]\n", note, "general")
    assert view.content_sha256 == compute_content_sha256("![[pic.png]]\n") and view.images == ()
    monkeypatch.setattr(nv, "_switch_on", lambda domain: True)
    monkeypatch.delenv("ARTMIND_IMAGE_MODEL")
    assert nv.note_view("![[pic.png]]\n", note, "general").images == ()
```

- [ ] **Step 2: Run to see them fail**

Run: `uv run --group dev pytest test/test_note_view.py -v`
Expected: FAIL, `ImportError: ... note_view`.

- [ ] **Step 3: Implement**

```python
# artmind/note_view.py
"""A vault note as ingestion sees it (spec docs/superpowers/specs/2026-12-18-note-and-html-images-design.md §1-§3).

`note_view(body, note_path, domain)` decides the images the note embeds (resolved in the vault),
its version hash (`note_images.content_sha256`: the plain body hash when it has none) and the body
its extraction reads. `extraction_body()` uses cached descriptions only and never calls a model, so
`extract_kg`, the chunk-cache check, `vault resolve` and `docs reindex` all see the body
`_ingest_vault_native` chunked. `describe()` is the one place a note's images are described
(through `image_descriptions`). Off when the domain's schema says `describe_note_images: false` or
no `ARTMIND_IMAGE_MODEL` is configured: the note is then exactly its body."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from artmind import image_descriptions, note_images


def _vault_root() -> Path | None:
    import paths

    return Path(paths.ARTMIND_VAULT_DIR) if paths.ARTMIND_VAULT_DIR else None


def _switch_on(domain: str | None) -> bool:
    from artmind.schema_validate import domain_describe_note_images

    return domain_describe_note_images(domain) if domain else True


def _model() -> str | None:
    from utils.functions import load_env

    return load_env().get("ARTMIND_IMAGE_MODEL") or None


@dataclass(frozen=True)
class NoteView:
    body: str
    model: str | None
    resolved: dict  # embed target -> Path | None
    images: tuple  # sorted distinct shas of resolved images
    uncached: tuple  # the shas among them with no cached description by `model`
    content_sha256: str

    def _sha_of(self) -> dict:
        return {p: image_descriptions.image_sha(p) for p in self.resolved.values() if p is not None}

    def extraction_body(self) -> str:
        if not self.images:
            return self.body
        shas = self._sha_of()
        return note_images.indexed_body(
            self.body, self.resolved, lambda p: image_descriptions.lookup(shas[p], self.model))

    def describe(self) -> tuple[str, dict]:
        """`(body with descriptions, stats)`; calls the image model for uncached images."""
        embeds = len(note_images.find_embeds(self.body)) if self.model else 0
        unresolved = sum(1 for p in self.resolved.values() if p is None)
        stats = {"embeds": embeds, "described": 0, "cached": 0, "failed": 0, "unresolved": unresolved}
        if not self.images:
            return self.body, stats
        shas = self._sha_of()
        failed: set[str] = set()

        def one(path: Path) -> str | None:
            sha = shas[path]
            if sha not in self.uncached:
                stats["cached"] += 1
                return image_descriptions.lookup(sha, self.model)
            description = image_descriptions.describe(path, self.model)
            if description:
                stats["described"] += 1
            else:
                stats["failed"] += 1
                failed.add(sha)
            return description

        body = note_images.indexed_body(self.body, self.resolved, one)
        if failed:
            stats["failed_shas"] = sorted(failed)
        return body, stats


def note_view(body: str, note_path: Path, domain: str | None) -> NoteView:
    root = _vault_root()
    model = _model()
    if root is None or model is None or not _switch_on(domain):
        return NoteView(body, None, {}, (), (), note_images.content_sha256(body, []))
    resolved = note_images.resolve_all(body, Path(note_path), root)
    shas = sorted({image_descriptions.image_sha(p) for p in resolved.values() if p is not None})
    # A missing file still changes the hash: its target is part of the note's image set.
    marks = shas + [f"missing:{t}" for t, p in sorted(resolved.items()) if p is None]
    uncached = tuple(s for s in shas if image_descriptions.lookup(s, model) is None)
    return NoteView(body, model, resolved, tuple(shas), uncached, note_images.content_sha256(body, marks))
```

`describe()` adds `failed_shas` only when an image failed (Task 5 stages it). A deleted image
leaves `images` empty but `resolved` holds `{"pic.png": None}`: `describe()` reports it as
`unresolved` and `content_sha256` differs from the plain hash through the `missing:` mark.
`_ingest_vault_native` (Task 5) therefore checks `view.resolved`, not only `view.images`.

- [ ] **Step 4: Run the tests**

Run: `uv run --group dev pytest test/test_note_view.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add artmind/note_view.py test/test_note_view.py
git commit -m "feat(ingest): a note's view decides its images, version hash and extraction body"
```

---

### Task 5: Note ingest uses the view

**Files:**
- Modify: `artmind/document_identity.py` (`decide_version`)
- Modify: `artmind/ingest.py`: `NotePlan`, `plan_vault_native`, `_ingest_vault_native`,
  `extract_kg` (~4917 `current_body`), `ingest_to_kg` back-compat split (~3996),
  `_build_file_result_from_db` (~455)
- Test: `test/test_note_image_ingest.py`

- [ ] **Step 1: Write the failing tests**

```python
# test/test_note_image_ingest.py
"""A vault note's embedded images through `ingest_file` (spec 2026-12-18 §2-§4). No LLM, no Neo4j."""
import json

import pytest

import artmind.ingest as ing
from artmind.document_identity import compute_content_sha256
from conftest import stage_as_extracted


@pytest.fixture
def nvault(ingest_env, monkeypatch):
    import paths
    from PIL import Image

    vault, _ = ingest_env
    monkeypatch.setattr(paths, "ARTMIND_VAULT_DIR", vault)
    monkeypatch.setenv("ARTMIND_IMAGE_MODEL", "vision")
    monkeypatch.setattr("artmind.note_view._switch_on", lambda domain: True)
    (vault / "notes").mkdir()
    Image.new("RGB", (5, 5), "red").save(vault / "notes" / "pic.png")
    calls = []
    monkeypatch.setattr(ing, "_describe_image", lambda image, model: calls.append(image.name) or "A red square.")
    monkeypatch.setattr("artmind.delta.apply_metadata_only", lambda **k: None)
    return vault, calls


def _note(vault, name, body):
    p = vault / "notes" / name
    p.write_text(body, encoding="utf-8")
    return p


def _chunks_text(result):
    from pathlib import Path

    return "".join(p.read_text() for p in sorted(Path(result["chunks_dir"]).glob("chunk_*.md")))


def test_a_note_without_images_keeps_its_plain_hash(nvault):
    vault, calls = nvault
    r = ing.ingest_file(_note(vault, "plain.md", "Just text.\n"), "vision", "general")
    assert r["content_sha256"] == compute_content_sha256("Just text.\n")
    assert calls == [] and "images" not in r


def test_the_chunks_carry_the_description_and_the_note_is_untouched(nvault):
    vault, calls = nvault
    note = _note(vault, "n.md", "Look: ![[pic.png]]\n")
    r = ing.ingest_file(note, "vision", "general")
    after = note.read_text()
    assert "> [!image] pic.png\n> A red square." in _chunks_text(r)
    assert "![[pic.png]]" in after and "A red square" not in after, "the vault note is never written with it"
    assert r["images"] == {"embeds": 1, "described": 1, "cached": 0, "failed": 0, "unresolved": 0}


def test_a_changed_image_with_the_same_text_is_a_new_version(nvault):
    from PIL import Image

    vault, _ = nvault
    note = _note(vault, "n.md", "![[pic.png]]\n")
    r1 = ing.ingest_file(note, "vision", "general")
    stage_as_extracted(ing.KG_DIR, r1)
    Image.new("RGB", (5, 5), "blue").save(vault / "notes" / "pic.png")
    r2 = ing.ingest_file(note, "vision", "general")
    assert r2["tier"] == "content" and r2["version"] == r1["version"] + 1


def test_an_unchanged_note_with_a_cached_image_is_metadata_only(nvault):
    vault, calls = nvault
    note = _note(vault, "n.md", "![[pic.png]]\n")
    stage_as_extracted(ing.KG_DIR, ing.ingest_file(note, "vision", "general"))
    r = ing.ingest_file(note, "vision", "general")
    assert r["tier"] == "metadata_only" and calls == ["pic.png"]


def test_a_failed_image_is_recorded_and_the_next_sync_retries_only_it(nvault, monkeypatch):
    from PIL import Image

    vault, calls = nvault
    Image.new("RGB", (5, 5), "green").save(vault / "notes" / "ok.png")
    monkeypatch.setattr(ing, "_describe_image",
                        lambda image, model: calls.append(image.name) or (None if image.name == "pic.png" else "fine"))
    note = _note(vault, "n.md", "![[pic.png]]\n\n![[ok.png]]\n")
    r1 = ing.ingest_file(note, "vision", "general")
    assert r1["provenance"]["images_failed"] and r1["images"]["failed"] == 1
    assert "![[pic.png]]" in _chunks_text(r1)
    stage_as_extracted(ing.KG_DIR, r1)

    calls.clear()
    monkeypatch.setattr(ing, "_describe_image", lambda image, model: calls.append(image.name) or "now")
    r2 = ing.ingest_file(note, "vision", "general")
    assert r2["tier"] == "content" and calls == ["pic.png"]
    assert "images_failed" not in r2["provenance"]


def test_switch_off_leaves_the_note_plain(nvault, monkeypatch):
    vault, calls = nvault
    monkeypatch.setattr("artmind.note_view._switch_on", lambda domain: False)
    r = ing.ingest_file(_note(vault, "n.md", "![[pic.png]]\n"), "vision", "general")
    assert r["content_sha256"] == compute_content_sha256("![[pic.png]]\n")
    assert calls == [] and "[!image]" not in _chunks_text(r)


def test_an_image_in_two_notes_and_as_its_own_document_makes_one_call(nvault):
    vault, calls = nvault
    ing.ingest_file(_note(vault, "a.md", "![[pic.png]]\n"), "vision", "general")
    ing.ingest_file(_note(vault, "b.md", "![x](pic.png)\n"), "vision", "general")
    ing.ingest_file(vault / "notes" / "pic.png", "vision", "general")
    assert len(calls) == 1


def test_extraction_reads_the_same_spliced_body(nvault):
    """`extract_kg`'s chunk-cache check must not re-split the note back to its plain body."""
    vault, _ = nvault
    note = _note(vault, "n.md", "![[pic.png]]\n")
    r = ing.ingest_file(note, "vision", "general")
    from pathlib import Path

    body = ing._note_extraction_body(note, "general")
    assert ing._chunk_cache_matches(Path(r["chunks_dir"]), body, 6000)
```

`test_an_image_in_two_notes_and_as_its_own_document_makes_one_call`: the standalone image is
described with model `"vision"` (`ingest_file`'s `image_model`) and the notes with
`ARTMIND_IMAGE_MODEL=vision`, so they share the cache entry. Keep both the same in the test.

- [ ] **Step 2: Run to see them fail**

Run: `uv run --group dev pytest test/test_note_image_ingest.py -v`
Expected: FAIL (no `images` in the result, no splice, `_note_extraction_body` missing).

- [ ] **Step 3: `decide_version` takes the hash**

In `artmind/document_identity.py`:

```python
def decide_version(body: str, existing_meta: dict, content_sha256: str | None = None) -> VersionDecision:
```

and its first line becomes

```python
    content_sha256 = content_sha256 or compute_content_sha256(body)
```

Add to the docstring: "`content_sha256`, when given, is the note's own hash (`note_view`: body
plus embedded images); else the body's."

- [ ] **Step 4: `NotePlan` and `plan_vault_native`**

In `artmind/ingest.py`, `NotePlan` gains two fields after `reextract`:

```python
    view: "object | None" = None  # note_view.NoteView of `body`
    images_retry: bool = False  # the last extraction left images undescribed (`images_failed`)
```

and `tier`:

```python
        return "content" if self.domain_changed or self.reextract or self.images_retry else self.version.tier
```

In `plan_vault_native`, replace `version=decide_version(body, baseline),` with the view-based
decision. Before the `return NotePlan(`:

```python
    from artmind.note_view import note_view

    view = note_view(body, source, effective_domain)
```

and in the constructor:

```python
        version=decide_version(body, baseline, view.content_sha256),
        reextract=reextract,
        view=view,
        images_retry=bool((staged or {}).get("images_failed")),
```

- [ ] **Step 5: `_ingest_vault_native` chunks the described body**

Replace

```python
    chunks = _split_markdown(body, chunk_size)
    chunks_dir = _chunks_dir(_chunks_key(effective_domain, source, resolution.artmind_id))
    _persist_chunks(chunks, chunks_dir, body=body)
```

with

```python
    if plan.view is not None and plan.view.images:
        body, image_stats = plan.view.describe()
        failed = image_stats.pop("failed_shas", [])
        file_result["images"] = image_stats
        if failed:
            file_result["provenance"]["images_failed"] = failed
    elif plan.view is not None and plan.view.resolved:
        file_result["images"] = plan.view.describe()[1]
    chunks = _split_markdown(body, chunk_size)
    chunks_dir = _chunks_dir(_chunks_key(effective_domain, source, resolution.artmind_id))
    _persist_chunks(chunks, chunks_dir, body=body)
```

(`provenance` lands in `document.json`, which is rebuilt on every extraction: an
`images_failed` that no longer applies is simply absent next time.)

- [ ] **Step 6: Every extraction reader uses the same body**

Add near `_chunk_cache_matches` in `artmind/ingest.py`:

```python
def _note_extraction_body(md_file: Path, domain: str | None) -> str:
    """The body extraction reads for `md_file`: a vault note's body with its embedded images'
    cached descriptions spliced in (`note_view`), else the plain body. Never calls a model."""
    _, body = _parse_md_frontmatter(md_file.read_text(encoding="utf-8"))
    if not _is_vault_native_markdown(md_file):
        return body
    from artmind.note_view import note_view

    return note_view(body, md_file, domain).extraction_body()
```

Use it at three sites:
1. `extract_kg` (~4919): `_, current_body = _parse_md_frontmatter(md_file.read_text(encoding="utf-8"))`
   → `current_body = _note_extraction_body(md_file, domain)`.
2. `ingest_to_kg` back-compat split (~3996): `_, body = _parse_md_frontmatter(md_file.read_text(encoding="utf-8"))`
   → `body = _note_extraction_body(md_file, domain)`.
3. `_build_file_result_from_db` (~459-460): keep `meta, body = ...` and replace
   `decision = decide_version(body, ingest_baseline(staged, meta))` with

```python
            from artmind.note_view import note_view

            view = note_view(body, registered_path, meta.get("_domain") or domain)
            decision = decide_version(body, ingest_baseline(staged, meta), view.content_sha256)
```

Leave `_document_valid_time`'s body read (~4106) plain: dates come from the author's text.

- [ ] **Step 7: Run the tests**

Run: `uv run --group dev pytest test/test_note_image_ingest.py test/test_note_view.py test/test_ingest_vault_native.py test/test_dry_run_ingest_sync.py -v`
Expected: PASS. A test failing in `test_ingest_vault_native.py` means a note without images no
longer hashes as before: fix the code (the plain hash must be kept), never the test.

- [ ] **Step 8: Commit**

```bash
git add artmind/document_identity.py artmind/ingest.py test/test_note_image_ingest.py
git commit -m "feat(ingest): a note's embedded images are described into its indexed text"
```

---

### Task 6: Other readers of a note's hash

**Files:**
- Modify: `artmind/vault_resolve.py` (`_note_state` ~264), `artmind/reindex.py` (~105)
- Test: `test/test_vault_resolve.py`, `test/test_reindex.py` (run, plus one test)

`vault resolve` picks the staging side whose `content_sha256` equals the merged note's hash, and
`docs reindex` stores the hash in the registry. For a note with images both must use the view's
hash, or a merge falls back to the fingerprint rule and the registry disagrees with staging.

- [ ] **Step 1: Write the failing test (append to `test/test_vault_resolve.py`)**

```python
def test_a_note_with_an_image_is_matched_by_its_image_aware_hash(repo, monkeypatch):
    import paths
    from PIL import Image

    from artmind import note_view as nv

    monkeypatch.setattr(paths, "ARTMIND_VAULT_DIR", repo)
    monkeypatch.setenv("ARTMIND_IMAGE_MODEL", "vision")
    monkeypatch.setattr(nv, "_switch_on", lambda domain: True)
    (repo / "notes").mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (4, 4), "red").save(repo / "notes" / "pic.png")
    body2 = "Body v2. ![[pic.png]]\n"
    sha2 = nv.note_view(body2, repo / NOTE, "general").content_sha256

    def folder(body, sha, obs):
        files = _doc_folder(body=body, obs=obs)
        doc = json.loads(files[f"{KG}/document.json"])
        doc["content_sha256"] = sha
        files[f"{KG}/document.json"] = json.dumps(doc, indent=2)
        return files

    base = {NOTE: _note("Body v1.\n"), "notes/pic.png": (repo / "notes" / "pic.png").read_bytes(),
            **_doc_folder(obs="[0]")}
    ours = _doc_folder(obs="[1]")
    theirs = {NOTE: _note(body2), **folder(body2, sha2, "[2]")}
    _conflict(repo, base, ours, theirs)

    [unit] = vr.resolve(repo)["resolved"]
    assert unit["side"] == "theirs" and "merged note" in unit["rule"]
```

- [ ] **Step 2: Run to see it fail**

Run: `uv run --group dev pytest test/test_vault_resolve.py -k image_aware -v`
Expected: FAIL (the rule is "the greater staging fingerprint").

- [ ] **Step 3: Implement**

`artmind/vault_resolve.py` `_note_state`, replace `return "body", compute_content_sha256(body)` with

```python
        from artmind.note_view import note_view

        meta, _ = _parse_md_frontmatter(text)
        domain = meta.get("_domain") if isinstance(meta.get("_domain"), str) else None
        return "body", note_view(body, note, domain).content_sha256
```

`artmind/reindex.py` ~105, replace `or compute_content_sha256(body)` with

```python
            or note_view(body, path, safe_domain).content_sha256
```

with `from artmind.note_view import note_view` at the top of that function. Leave the chunk-cache
rule in `vault_resolve` (~389, `CHUNK_CACHE_BODY_KEY`) as is: it falls back to a deterministic
pick and `extract_kg` re-checks the cache anyway.

- [ ] **Step 4: Run**

Run: `uv run --group dev pytest test/test_vault_resolve.py test/test_reindex.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add artmind/vault_resolve.py artmind/reindex.py test/test_vault_resolve.py
git commit -m "fix(vault): resolve and reindex read a note's image-aware hash"
```

---

### Task 7: html pages describe their local and `data:` images

**Files:**
- Modify: `artmind/html_convert.py`, `artmind/ingest.py` (`_convert_html_in_process`)
- Test: `test/test_html_images.py`; update `test/test_ingest_conversion.py` fake signatures

- [ ] **Step 1: Write the failing tests**

```python
# test/test_html_images.py
"""html images (spec 2026-12-18 §1): a local image at or below the page's folder and a data: URI
are exported and described; a remote src is never fetched; one outside the page's folder is
refused. Real docling HTML backend, no network."""
import base64
import io
import socket

import pytest

pytest.importorskip("docling")

from artmind.html_convert import convert_html


def _png(colour) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (12, 9), colour).save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("html conversion must not open a socket")

    monkeypatch.setattr(socket.socket, "connect", refuse)


def _page(tmp_path):
    site = tmp_path / "site"
    (site / "img").mkdir(parents=True)
    (site / "img" / "red.png").write_bytes(_png("red"))
    (tmp_path / "above.png").write_bytes(_png("blue"))
    data = "data:image/png;base64," + base64.b64encode(_png("green")).decode()
    page = site / "page.html"
    page.write_text(
        f'<html><body><p>one</p><img src="img/red.png" alt="local">'
        f'<p>two</p><img src="{data}" alt="inline">'
        f'<p>three</p><img src="https://example.com/x.png" alt="remote">'
        f'<p>four</p><img src="../above.png" alt="above"></body></html>', encoding="utf-8")
    return page


def test_local_and_data_images_are_exported_remote_and_outside_are_not(tmp_path, no_network):
    page = _page(tmp_path)
    md = tmp_path / "out" / "page.md"
    convert_html(page, md)
    body = md.read_text()
    exported = sorted((tmp_path / "out" / "page_artifacts").glob("*.png"))
    assert len(exported) == 2
    assert body.count("](page_artifacts/") == 2
    assert "remote" in body and "above" in body  # alt text kept for the two never loaded


def test_images_off_exports_nothing(tmp_path, no_network):
    page = _page(tmp_path)
    md = tmp_path / "out" / "page.md"
    convert_html(page, md, images=False)
    assert not (tmp_path / "out" / "page_artifacts").exists()
```

- [ ] **Step 2: Run to see them fail**

Run: `uv run --group dev pytest test/test_html_images.py -v`
Expected: FAIL (no artifacts exported; `images` keyword unknown).

- [ ] **Step 3: Implement `convert_html(..., images=True)`**

Replace `_docling_converter` and `convert_html` in `artmind/html_convert.py`, and rewrite the
module docstring's image paragraph:

```python
_converters: dict = {}


def _docling_converter(source: Path | None):
    """A converter per page when images are loaded (its folder is where local images may come
    from), the shared one otherwise."""
    from docling.datamodel.base_models import InputFormat
    from docling.document_converter import DocumentConverter

    if source is None:
        if None not in _converters:
            _converters[None] = DocumentConverter(allowed_formats=[InputFormat.HTML])
        return _converters[None]
    from docling.datamodel.backend_options import HTMLBackendOptions
    from docling.document_converter import HTMLFormatOption

    options = HTMLBackendOptions(
        fetch_images=True, enable_local_fetch=True, enable_remote_fetch=False,
        source_uri=Path(source).resolve(),
    )
    return DocumentConverter(
        allowed_formats=[InputFormat.HTML],
        format_options={InputFormat.HTML: HTMLFormatOption(backend_options=options)},
    )


def convert_html(source: Path, md_file: Path, *, images: bool = True) -> dict:
    """Convert `source` to `md_file`; with `images`, local images at or below the page's folder and
    `data:` URIs are exported to `<md stem>_artifacts/` and linked (described afterwards by
    `ingest._describe_images`). Returns what conversion.json records. Raises when docling fails."""
    from docling_core.types.doc.base import ImageRefMode

    doc = _docling_converter(source if images else None).convert(source).document
    tidy_tables(doc)
    md_file.parent.mkdir(parents=True, exist_ok=True)
    doc.save_as_markdown(
        md_file,
        artifacts_dir=Path(f"{md_file.stem}_artifacts"),
        image_mode=ImageRefMode.REFERENCED,
        compact_tables=True,
    )
    md_file.write_text(normalise_tables(md_file.read_text(encoding="utf-8")), encoding="utf-8")
    loaded = sum(1 for p in doc.pictures if p.image is not None)
    return {"images_loaded": loaded} if images else {}
```

New image paragraph for the docstring: "Images: with `images` on (the default; the domain's
`describe_note_images: false` turns it off), a local `src` at or below the page's own folder and a
`data:` URI are loaded and exported to `<stem>_artifacts/`, then described like every exported
picture. docling refuses an absolute path and a `src` above the page's folder; a remote `src` is
never fetched (`enable_remote_fetch` off): it keeps its alt text and `<!-- image -->`."

If `test/test_html_convert.py::test_an_html_page_becomes_markdown...` asserts `record == {}`,
change it to `record == {"images_loaded": 0}` (its only image is remote).

- [ ] **Step 4: Pass the switch from ingest**

Thread a keyword, no module state. In `artmind/ingest.py`:

1. `_convert_binary_via_docling(dest_path, image_model, *, key, reuse_image_descriptions=False, describe_images: bool = True)`.
2. Its html branch: `_convert_html_in_process(dest_path, md_file, record, images=describe_images)`.
3. `_convert_html_in_process(dest_path, md_file, record, *, images: bool = True)` calls
   `convert_html(dest_path, md_file, images=images)`.
4. The two domain-aware callers pass the switch: in `_ingest_binary_derived` (~2341) and
   `_ingest_binary_to_note` (~2652) add
   `describe_images=domain_describe_note_images(effective_domain)` with
   `from artmind.schema_validate import domain_describe_note_images` at the call. The ad-hoc caller
   (~1832, no domain) keeps the default.

Test fakes of `_convert_binary_via_docling` take `**kwargs` already (`git grep -n "def _fake_docling\|def fake_docling" test`); fix any that does not.

Update `test/test_ingest_conversion.py`'s two html fakes to accept the keyword:
`def fake_convert(path, md_file, **kwargs):` and `def boom(path, md_file, **kwargs):`.

- [ ] **Step 5: Run**

Run: `uv run --group dev pytest test/test_html_images.py test/test_html_convert.py test/test_ingest_conversion.py test/test_index_lite_describe.py -v`
Expected: PASS. (`index_lite/convert.py` calls `convert_html(source, md)`: with the default
`images=True` it now exports images into its tmp dir. index-lite must keep its promise "never
fetches or exports an image": change that call to `convert_html(source, md, images=False)`.)

- [ ] **Step 6: Commit**

```bash
git add artmind/html_convert.py artmind/ingest.py artmind/index_lite/convert.py test/test_html_images.py test/test_html_convert.py test/test_ingest_conversion.py
git commit -m "feat(ingest): html pages describe their local and data: images, never remote"
```

---

### Task 8: The dry run counts image calls

**Files:**
- Modify: `artmind/cli_conventions.py` (`EFFECT_KINDS`), `artmind/ingest_plan.py`
- Test: `test/test_dry_run_ingest_sync.py` (append)

- [ ] **Step 1: Write the failing test (append)**

```python
def test_uncached_note_images_are_counted_and_cached_ones_are_not(pvault, monkeypatch):
    from PIL import Image

    monkeypatch.setenv("ARTMIND_IMAGE_MODEL", "vision")
    monkeypatch.setattr("artmind.note_view._switch_on", lambda domain: True)
    monkeypatch.setattr(ing, "_describe_image", lambda *a: pytest.fail("a dry run makes no call"))
    (pvault / "notes").mkdir(exist_ok=True)
    Image.new("RGB", (4, 4), "red").save(pvault / "notes" / "a.png")
    Image.new("RGB", (4, 4), "blue").save(pvault / "notes" / "b.png")
    _write(pvault, "notes/pics.md", "![[a.png]] ![[b.png]] ![[a.png]]\n")
    from artmind import image_descriptions as idesc

    idesc._store(idesc.image_sha(pvault / "notes" / "b.png"), "vision", "cached")

    out = _dry(pvault)

    entry = _by_path(out)["notes/pics.md"]
    assert entry["images"] == 1
    assert entry["llm_calls"] == 4 + 1, "one chunk (three steps + a summary) + one uncached image"
    kinds = {c["kind"]: c["count"] for c in out["effect"]["changes"]}
    assert kinds["image_description"] == 1
```

The `.png` files are not mapped (`MANIFEST` maps `notes/**`): check whether
`collect_ingest_files` picks up `notes/a.png` as its own document. If it does, the plan also lists
them as `kind: image`, each with its own description call; then assert on `notes/pics.md` only and
on `image_description` counting the note's uncached images, and leave the image entries as they
are.

- [ ] **Step 2: Run to see it fail**

Run: `uv run --group dev pytest test/test_dry_run_ingest_sync.py -k uncached_note_images -v`
Expected: FAIL (`KeyError: 'images'`).

- [ ] **Step 3: Implement**

`artmind/cli_conventions.py`: add `"image_description"` to `EFFECT_KINDS`.

`artmind/ingest_plan.py` `plan_file`, note branch, content tier:

```python
        if plan.tier == "content":
            view = plan.view
            images = len(view.uncached) if view is not None else 0
            chunks = len(ingest._split_markdown(view.extraction_body() if view else plan.body, chunk_size))
            body_changed = plan.version.tier == "content"
            reason = ("new" if plan.is_new else "changed" if body_changed
                      else "domain_change" if plan.domain_changed
                      else "images_retry" if plan.images_retry else "reextract")
            return _entry(f, root, "note", "content", eff, reason=reason, chunks=chunks,
                          llm_calls=llm_calls(chunks, schema=load_schema(eff)) + images,
                          **({"images": images} if images else {}), **extra)
```

`effect_for`: after the `for kind, group in ...` loop,

```python
    images = sum(p.get("images", 0) for p in content)
    if images:
        changes.append(Change("image_description", images,
                              [p["path"] for p in content if p.get("images")]))
```

and add to the summary f-string, before the final `.`:
`f"{f'; {images} image description(s) send images to the image model' if images else ''}"`.

Treat `reason == "images_retry"` as a re-extraction in `effect_for`'s `redone` filter:
`p["reason"] in ("reextract", "domain_change", "images_retry")`.

- [ ] **Step 4: Run**

Run: `uv run --group dev pytest test/test_dry_run_ingest_sync.py test/test_cli_conventions.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add artmind/cli_conventions.py artmind/ingest_plan.py test/test_dry_run_ingest_sync.py
git commit -m "feat(ingest): sync dry run counts note image descriptions"
```

---

### Task 9: `ingest sync` reports an `images` block

**Files:**
- Modify: `artmind/cli.py` (`ingest_sync`, ~1334-1410)
- Test: `test/test_note_image_ingest.py` (append)

- [ ] **Step 1: Write the failing test (append)**

```python
def test_sync_reports_image_counts(nvault, monkeypatch):
    from click.testing import CliRunner

    from artmind.cli import cli

    vault, _ = nvault
    (vault / ".artmind" / "vault.yaml").write_text('ingest:\n  mappings:\n    - path: "notes/*.md"\n      domain: general\n')
    monkeypatch.setattr("artmind.cli._get_available_domains", lambda: ["general"])
    monkeypatch.setattr("artmind.cli.ingest_to_kg", lambda *a, **k: True)
    _note(vault, "n.md", "![[pic.png]]\n\n![[gone.png]]\n")

    out = CliRunner().invoke(cli, ["ingest", "sync", str(vault), "--compact"])
    assert out.exit_code == 0, out.output
    payload = json.loads(out.stdout)
    assert payload["images"] == {"embeds": 2, "described": 1, "cached": 0, "failed": 0, "unresolved": 1}
```

Adjust the patch target of `ingest_to_kg` to wherever `ingest_sync` imports it from (`git grep -n "ingest_to_kg" artmind/cli.py`).

- [ ] **Step 2: Run to see it fail**

Run: `uv run --group dev pytest test/test_note_image_ingest.py -k sync_reports -v`
Expected: FAIL (`KeyError: 'images'`).

- [ ] **Step 3: Implement**

In `ingest_sync`, before the file loop: `image_totals: dict[str, int] = {}`. After
`result = ingest_file(...)`:

```python
            for k, v in (result.get("images") or {}).items():
                if isinstance(v, int):
                    image_totals[k] = image_totals.get(k, 0) + v
```

In the final `_echo_json({...})`, after the `vocabulary` line:

```python
        **({"images": image_totals} if image_totals.get("embeds") else {}),
```

Counts only: never names, paths or descriptions.

- [ ] **Step 4: Run, then regenerate plugin fixtures**

Run: `uv run --group dev pytest test/test_note_image_ingest.py test/test_plugin_fixtures.py -v`
If a plugin fixture changes: `ARTMIND_REGEN_PLUGIN_FIXTURES=1 uv run --group dev pytest test/test_plugin_fixtures.py`, then `just obsidian-plugin-test`.
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add artmind/cli.py test/test_note_image_ingest.py obsidian/artmind-obsidian/test/fixtures
git commit -m "feat(ingest): sync reports embedded image counts"
```

---

### Task 10: Keep the cache out of git

**Files:**
- Modify: `artmind/vault.py` (`GITIGNORE_BLOCK`), `test/test_vault_doctor.py`

- [ ] **Step 1: Edit the block**

In `GITIGNORE_BLOCK`, change the header `# ── artmind (v7) ─...` to `(v8)` (keep the line's total
width), and after the `embedding_cache.sqlite-wal` line add:

```
# Image descriptions (artmind/image_descriptions.py), keyed by image content:
# private, machine-local, rebuildable by describing again.
.artmind/data/image_descriptions/
```

- [ ] **Step 2: Update the doctor expectations**

`test/test_vault_doctor.py`: `"this artmind writes v7"` → `"this artmind writes v8"` (two places).
Run `git grep -n "(v7)\|writes v7" -- test artmind obsidian` and update every other hit.

- [ ] **Step 3: Run**

Run: `uv run --group dev pytest test/test_vault_doctor.py test/test_vault.py test/test_plugin_fixtures.py -v`
Expected: PASS (regenerate the `vault-doctor` plugin fixture if it changed, as in Task 9).

- [ ] **Step 4: Commit**

```bash
git add artmind/vault.py test/test_vault_doctor.py obsidian/artmind-obsidian/test/fixtures
git commit -m "chore(vault): gitignore block v8 keeps image descriptions out of git"
```

---

### Task 11: Docs

**Files:** `CLAUDE.md`, `docs/INSTALL.md`, `docs/ingestion-paths.md`,
`docs/superpowers/specs/2026-12-17-image-conversion-study.md`,
`artmind/skills/artmind-ingestion-helper/SKILL.md`

- [ ] **Step 1:** `CLAUDE.md`, row "Images, `.doc`, docling models, IPv4": replace the sentence
"Known gaps: images in markdown notes and html are not described (design pending...)" with:
"Images in notes and html (spec `docs/superpowers/specs/2026-12-18-note-and-html-images-design.md`):
every image description goes through `artmind/image_descriptions.py` (cache `<data>/image_descriptions/<sha>.json`,
by image content, model and `IMAGE_PROMPT_VERSION`; gitignored, private), so a picture is described once
wherever it appears. A vault note's embeds (`artmind/note_images.py`: `![[x.png]]`, `![alt](x.png)`,
resolved note-relative, vault root, unique basename, never outside the vault) are spliced as
`> [!image]` callouts into the body extraction reads (`artmind/note_view.py`, also read by
`extract_kg`, `vault resolve` and `docs reindex`); the vault `.md` is never written; the version hash
covers the body plus image shas (plain body hash with none); a failed image keeps its embed, is
recorded as `images_failed` in `document.json` and retried by the next sync. html loads local images at
or below the page's folder and `data:` URIs (docling `enable_local_fetch`), never remote. Schema
`describe_note_images: false` turns both off (not inherited); no `ARTMIND_IMAGE_MODEL` leaves notes
plain. `ingest sync` JSON `images` block (counts); dry run counts uncached images (`image_description`).
Known gap: remote images are never fetched."

- [ ] **Step 2:** `docs/INSTALL.md` Images section: add one paragraph saying the same for users
(what is described, where the cache lives, that images go to the configured image model, how to turn
it off per domain, that remote images are never fetched).

- [ ] **Step 3:** `docs/ingestion-paths.md`: in path 1 (notes), one sentence that embedded images
are described into the indexed text and the note is never rewritten.

- [ ] **Step 4:** The study spec's "Known gaps": strike "images in notes/html not described" with
"built 2026-12-18 (spec 2026-12-18-note-and-html-images-design.md)"; keep "remote images never fetched".

- [ ] **Step 5:** `artmind-ingestion-helper/SKILL.md`: a short "Images in notes" note: what the
`images` block means, `describe_note_images: false`, `ingest sync --reextract` for html pages.

- [ ] **Step 6: Commit**

```bash
git add CLAUDE.md docs/INSTALL.md docs/ingestion-paths.md docs/superpowers/specs/2026-12-17-image-conversion-study.md artmind/skills/artmind-ingestion-helper/SKILL.md
git commit -m "docs: images in notes and html pages"
```

---

### Task 12: Full suite and one real check

- [ ] **Step 1:** `just dev-test` (about 3 minutes). Expected: all pass. Fix any failure in code,
not by loosening a test, unless the test pinned the old behaviour on purpose (html `record == {}`,
the gitignore block version, plugin fixtures): then update it and say so in the commit.

- [ ] **Step 2:** `just obsidian-plugin-test`. Expected: PASS.

- [ ] **Step 3: Real check, counts only, on brain01-v2** (private vault: report numbers, never
note names, text or descriptions). From inside the vault:

```bash
cd ~/artmind_vaults/brain01-v2 && ARTMIND_NO_PROXY=1 env -u ANTHROPIC_BASE_URL artmind ingest sync . --dryRun --compact
```

Report: notes whose tier is `content` with `images`, and the `image_description` count. Stop and
ask the user before the real run (it sends images to the image model and re-extracts those notes).

- [ ] **Step 4:** Record the result in the shared notes folder (counts only) and report to the user.

---

## Self-review (done while writing)

- Spec coverage:
  - §1 cache: Task 1.
  - §1 note_images: Task 2.
  - §1 html: Task 7, narrowed to the page's folder and recorded in the docs.
  - §1 NotePlan and hash: Tasks 4–5.
  - §2 plain hash kept, dry-run counts and the edge-case table:
    - changed image: Task 5;
    - deleted image: Task 4;
    - duplicate embed: Task 2;
    - shared image: Task 5;
    - svg, pdf and remote: Task 2;
    - oversized image: unchanged, `_fit_image`;
    - `_Inbox`: resolves like any folder; `_SKIP_DIRS` does not list it;
    - switch off: Tasks 4–5.
  - §3:
    - failure and retry: Task 5;
    - standalone failure unchanged;
    - html placeholder: Task 7;
    - no model: Task 4;
    - schema switch: Task 3;
    - privacy and gitignore: Task 10;
    - `vault doctor`: `check_tracked_ignored` already fails a tracked ignored path;
    - `images` block: Task 9.
  - §4 tests: Tasks 1–9 and 12.
- Types: `note_view.NoteView` fields are used the same way in Tasks 4, 5 and 8:
  - `images` (tuple of shas);
  - `uncached` (tuple);
  - `resolved` (dict);
  - `content_sha256`;
  - `extraction_body()`;
  - `describe()` returning `(body, stats)`, where stats may hold `failed_shas`.
- `decide_version(body, baseline, content_sha256)` is used in Tasks 5 and 6.
