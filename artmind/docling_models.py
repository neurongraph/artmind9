"""Load docling's layout and table models from the local cache when they are there.

docling fetches its pdf/image models from the Hugging Face hub by repo id. The
hub client then asks huggingface.co whether the cached snapshot is current on
every run, even when the weights are on disk. On a network where that request
hangs (an IPv6 address that never answers), a pdf conversion waits about
600 s before docling falls back to the cache (measured 2026-12-17: 605 s per
conversion online, 5 s with `HF_HUB_OFFLINE=1`; spec
`docs/superpowers/specs/2026-12-17-image-conversion-study.md`).

`offline_env()` gives the environment for a docling run: `HF_HUB_OFFLINE=1`
when every model the standard pdf pipeline loads is already cached at the
revision docling asks for, else nothing, so a fresh machine still downloads
them once. The repos and revisions are read from docling's own option objects,
so an upgrade that changes them is followed, and a model it cannot name makes
the check answer "not cached" (online, as before). `audio_convert` does the
same for Whisper (`_cached_model_path`).

Never raises. `ARTMIND_DOCLING_OFFLINE=auto|on|off` (default `auto`): `on`
always sets the flag (a missing model then fails the conversion), `off` never
does.
"""

from __future__ import annotations

import logging
import os

_log = logging.getLogger(__name__)

#: The table-structure model, which docling names in code rather than in its
#: options (`TableStructureModel.download_models`, docling 2.156).
_TABLEFORMER = ("docling-project/docling-models", "v2.3.0")

_answer: dict[tuple, bool] = {}


def pipeline_models() -> list[tuple[str, str | None]]:
    """(repo_id, revision) of every hub model the default pdf/image pipeline
    loads with artmind's CLI options. Empty when docling cannot be read."""
    models: list[tuple[str, str | None]] = []
    try:
        from docling.datamodel.pipeline_options import PdfPipelineOptions

        spec = PdfPipelineOptions().layout_options.model_spec
        models.append((spec.repo_id, spec.revision))
    except Exception as exc:  # noqa: BLE001 - an unknown docling: stay online
        _log.debug("docling layout model spec unreadable: %s", exc)
        return []
    try:
        from docling.models.stages.table_structure import table_structure_model as tsm

        source = _module_source(tsm)
        if _TABLEFORMER[0] in source and _TABLEFORMER[1] in source:
            models.append(_TABLEFORMER)
        else:
            return []  # docling moved the table model: do not guess
    except Exception as exc:  # noqa: BLE001
        _log.debug("docling table model unreadable: %s", exc)
        return []
    return models


def _module_source(module) -> str:
    import inspect

    return inspect.getsource(module)


def _cached(repo_id: str, revision: str | None) -> bool:
    try:
        from huggingface_hub import snapshot_download

        snapshot_download(repo_id, revision=revision, local_files_only=True)
        return True
    except Exception:  # noqa: BLE001 - not cached, or no hub client
        return False


def models_cached() -> bool:
    """Is every pipeline model on disk at the revision docling asks for?"""
    models = pipeline_models()
    if not models:
        return False
    key = tuple(models)
    if key not in _answer:
        _answer[key] = all(_cached(r, v) for r, v in models)
    return _answer[key]


def offline_env(env: dict | None = None) -> dict[str, str]:
    """Extra environment for a docling pdf/image run (see the module doc)."""
    mode = ((env or os.environ).get("ARTMIND_DOCLING_OFFLINE") or "auto").strip().lower()
    if mode == "off":
        return {}
    if mode == "on" or models_cached():
        return {"HF_HUB_OFFLINE": "1"}
    return {}


def _reset() -> None:
    """Forget the cached answer (tests)."""
    _answer.clear()
