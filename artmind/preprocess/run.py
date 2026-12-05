"""One recipe over one text (spec 2026-12-05 §3, §7).

`recipe_for` says which recipe, if any, a domain binds to a source type; `run_recipe` runs its
steps in order. A step that raises keeps its input and says why: preprocessing never costs the
document. The record carries no document text; `details` (corrections and proposals, with
offsets) is private like the text and goes to `<key>_chunks/preprocess.json`.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

from loguru import logger

RAW_FILE = "raw.md"
DETAILS_FILE = "preprocess.json"


@dataclass
class PrepResult:
    body: str
    record: dict
    details: dict = field(default_factory=dict)


def recipe_for(domain: str, source_type: str):
    """The `LoadedRecipe` `domain` binds to `source_type`, or None when unbound. Raises
    `RecipeError` when the bound recipe is missing or invalid."""
    from artmind.preprocess.store import load_recipe
    from artmind.schema_validate import domain_preprocess_recipe

    name = domain_preprocess_recipe(domain, source_type)
    return load_recipe(name) if name else None


def resolve_model() -> str:
    """The model the stage calls: the extraction model from `config.env` (`ARTMIND_KG_LLM_MODEL`,
    default per `ARTMIND_KG_LLM_PROVIDER`), as `ingest sync` and `ingest summarise` resolve it."""
    from utils.functions import load_env, resolve_llm_model

    return resolve_llm_model(load_env())


def run_recipe(raw: str, recipe, *, domain: str, schema: dict, model: str | None = None,
               session_factory=None) -> PrepResult:
    """Run every step of `recipe` (a `LoadedRecipe`) over `raw`, in order."""
    from artmind.preprocess.llm_step import run_llm_step
    from artmind.preprocess.names_step import run_names_step

    model = model or resolve_model()
    spec = recipe.spec
    text = raw
    steps: list[dict] = []
    details: dict = {"corrections": [], "proposals": []}
    proposals: list[dict] = []
    names: list[str] = []
    corrected_from: set[str] = set()
    for step in spec.steps:
        try:
            if step.kind == "names":
                text, rec, det = run_names_step(text, domain=domain, schema=schema, step=step,
                                                session_factory=session_factory)
                details["corrections"] += [{**c, "step": step.id} for c in det["corrections"]]
                details["proposals"] += [{**p, "step": step.id} for p in det["proposals"]]
                proposals, names = det["proposals"], det["known"]
                corrected_from |= {c["from"] for c in det["corrections"]}
            else:
                text, rec = run_llm_step(
                    text, step, recipe.prompts[step.prompt], recipe=spec.name, version=spec.version,
                    model=model, proposals=proposals, names=names, corrected_from=corrected_from,
                )
        except Exception as e:  # a step never fails the ingest: keep its input, say why
            logger.warning("Preprocess step {!r} of {!r} failed, keeping its input: {}", step.id, spec.name, e)
            rec = {"id": step.id, "fell_back": True, "reason": f"{type(e).__name__}: {e}"}
        steps.append(rec)
    record = {
        "recipe": spec.name, "version": spec.version, "model": model, "steps": steps,
        "raw_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
    }
    return PrepResult(body=text, record=record, details=details)


def summary(record: dict) -> dict:
    """The counts `job-status` shows (spec §7): no text, no names."""
    steps = record.get("steps") or []
    return {
        "recipe": record.get("recipe"),
        "steps": len(steps),
        "corrections": sum(int(s.get("corrections") or 0) for s in steps),
        "proposals": sum(int(s.get("proposals") or 0) for s in steps),
        "fell_back": [s["id"] for s in steps if s.get("fell_back")],
        **({"error": record["error"]} if record.get("error") else {}),
    }
