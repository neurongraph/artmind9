"""One-line descriptions from a bounded sample (spec §5), cached by content sha, never pruned.

The sample goes to index-lite's own model (`artmind.index_lite.models`: `ARTMIND_INDEX_LLM_*`,
else the vault's provider and extraction model): **file content leaves the machine** unless that
model is local or the root says `llm: off`. Image content goes to `ARTMIND_INDEX_IMAGE_*` (else
`ARTMIND_IMAGE_MODEL`) only with `images: on`. A failed call is never retried on another provider.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from artmind.index_lite.sidecar import atomic_write_text

INDEX_DESC_PROMPT_VERSION = 1
IMAGE_DESC_PROMPT_VERSION = 1
SAMPLE_ENV = "ARTMIND_INDEX_SAMPLE_CHARS"
DEFAULT_SAMPLE_CHARS = 4000
DESCRIPTION_CHARS = 200

_PROMPT = """You are writing one row of a folder index: what a file is, for someone searching later.

File name: {name}
Folder: {folder}

Content sample (it may be cut off):
<<<
{sample}
>>>

Reply with ONE line of at most {limit} characters saying what this file is: its kind, its
subject, who or what it concerns and the period it covers when the sample says so. No quotes,
no preamble, no markdown."""

_IMAGE_PROMPT = ("Describe this image in one line of at most 200 characters: what it shows and, "
                 "if it is a document, chart or screenshot, what it is about. No preamble.")


def sample_chars(env: dict | None = None) -> int:
    raw = (env if env is not None else os.environ).get(SAMPLE_ENV)
    try:
        value = int(raw) if raw else DEFAULT_SAMPLE_CHARS
    except ValueError:
        return DEFAULT_SAMPLE_CHARS
    return max(500, min(value, 50_000))


def cache_dir() -> Path:
    import paths

    return Path(paths.LOGS_DIR) / "index-lite-cache"


def text_model() -> str:
    from artmind.index_lite import models

    return models.load().text.model


def image_model() -> str:
    from artmind.index_lite import models

    return models.load().require_image().model


def prompt_for(name: str, folder: str, sample: str) -> str:
    return _PROMPT.format(name=name, folder=folder or ".", sample=sample, limit=DESCRIPTION_CHARS)


def _key(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def _cached(key: str) -> str | None:
    try:
        data = json.loads((cache_dir() / f"{key}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    value = data.get("description") if isinstance(data, dict) else None
    return value if isinstance(value, str) else None


def _store(key: str, description: str, **meta: object) -> None:
    atomic_write_text(cache_dir() / f"{key}.json", json.dumps({"description": description, **meta}))


def clean(answer: str | None) -> str | None:
    """The first non-empty line, unquoted and cut to the limit at a word boundary."""
    if not answer:
        return None
    line = next((ln.strip() for ln in answer.splitlines() if ln.strip()), "")
    line = line.strip("\"'`* ").replace("|", "/")
    if not line:
        return None
    if len(line) > DESCRIPTION_CHARS:
        cut = line[:DESCRIPTION_CHARS].rsplit(" ", 1)[0]
        line = (cut or line[:DESCRIPTION_CHARS]).rstrip(",;: ") + "…"
    return line


def _describe_llm(model: str, prompt: str) -> str | None:
    """The single text-model seam (tests stub it). A failure is None, never an exception."""
    from artmind.extraction import call_llm
    from artmind.index_lite import models

    try:
        env = models.load().text.env
        # No answer cap: on some endpoints a capped call spends the cap and returns no text
        # (finish `length`, empty content) even at 400 tokens, while the uncapped answer is
        # one short line. The prompt asks for one line and `clean` cuts it to DESCRIPTION_CHARS.
        return call_llm(model, prompt, call_type="index_lite", env=env, num_ctx=models.num_ctx(env))
    except Exception:
        return None


def _describe_image_llm(model: str, image: Path) -> str | None:
    """The single image-model seam (tests stub it). A failure is None."""
    from artmind.extraction import describe_image, image_timeout
    from artmind.index_lite import models

    try:
        env = models.load().require_image().env
        return describe_image(image, model, _IMAGE_PROMPT, image_timeout(env), env)
    except Exception:
        return None


class Describer:
    """Counts the calls a run makes and the cache hits it saves."""

    def __init__(self, model: str | None = None, img_model: str | None = None) -> None:
        self._model = model
        self._image_model = img_model
        self.calls = 0
        self.image_calls = 0
        self.cache_hits = 0
        self.failures = 0

    @property
    def model(self) -> str:
        if self._model is None:
            self._model = text_model()
        return self._model

    def cached(self, content_sha: str) -> str | None:
        """The stored description for this content, so a hit costs no conversion either."""
        hit = _cached(_key("desc", content_sha, INDEX_DESC_PROMPT_VERSION, self.model))
        if hit is not None:
            self.cache_hits += 1
        return hit

    def describe(self, *, content_sha: str, name: str, folder: str, sample: str) -> str | None:
        key = _key("desc", content_sha, INDEX_DESC_PROMPT_VERSION, self.model)
        hit = _cached(key)
        if hit is not None:
            self.cache_hits += 1
            return hit
        self.calls += 1
        description = clean(_describe_llm(self.model, prompt_for(name, folder, sample)))
        if description is None:
            self.failures += 1
            return None
        _store(key, description, prompt_version=INDEX_DESC_PROMPT_VERSION, model=self.model)
        return description

    def describe_image(self, image: Path) -> str | None:
        if self._image_model is None:
            self._image_model = image_model()
        sha = hashlib.sha256(image.read_bytes()).hexdigest()
        key = _key("image", sha, IMAGE_DESC_PROMPT_VERSION, self._image_model)
        hit = _cached(key)
        if hit is not None:
            self.cache_hits += 1
            return hit
        self.image_calls += 1
        description = clean(_describe_image_llm(self._image_model, image))
        if description is None:
            self.failures += 1
            return None
        _store(key, description, prompt_version=IMAGE_DESC_PROMPT_VERSION, model=self._image_model)
        return description


def readme_block(model: str, prompt: str, cache_parts: tuple, describer: "Describer") -> str | None:
    """One project-folder README block, cached by (samples, current block, version, model)."""
    from artmind.index_lite import readme

    key = _key("readme", *cache_parts, readme.README_PROMPT_VERSION, model)
    hit = _cached(key)
    if hit is not None:
        describer.cache_hits += 1
        return hit
    describer.calls += 1
    block = readme.clean_block(readme._readme_llm(model, prompt))
    if block is None:
        describer.failures += 1
        return None
    _store(key, block, prompt_version=readme.README_PROMPT_VERSION, model=model)
    return block
