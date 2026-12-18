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


def _default_cache_dir() -> Path:
    import paths

    return Path(paths.ARTMIND_DATA_DIR) / "image_descriptions"


def cache_dir() -> Path:
    return _default_cache_dir()


_SHA_MEMO: dict[tuple, str] = {}


def image_sha(image: Path) -> str:
    """sha256 of the image's bytes, memoised by (resolved path, mtime, size)."""
    path = Path(image)
    st = path.stat()
    key = (str(path.resolve()), st.st_mtime_ns, st.st_size)
    sha = _SHA_MEMO.get(key)
    if sha is None:
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        _SHA_MEMO[key] = sha
    return sha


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
