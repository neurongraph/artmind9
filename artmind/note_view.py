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
