"""Runs the reconstruction check (spec 2026-12-10 §13): two LLM calls per sampled chunk, answers
cached under `logs/extraction-check-cache/` (key: prompt, model, PROMPT_VERSION), the run under
`logs/extraction-check/<timestamp>.json`. Both are private: they hold claims written from corpus
text. The LLM is a callable `prompt -> answer text`, injected by tests.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from artmind.extraction_check import prompts
from artmind.extraction_check.sample import render_facts

LLM = Callable[[str], str]
WRITER_OUT_CHARS = 1500


def runs_dir() -> Path:
    import paths

    return Path(paths.LOGS_DIR) / "extraction-check"


def cache_dir() -> Path:
    import paths

    return Path(paths.LOGS_DIR) / "extraction-check-cache"


def default_llm(model: str) -> LLM:
    from artmind.extraction import call_llm

    return lambda prompt: call_llm(model, prompt, call_type="extraction_check")


def _key(prompt: str, model: str) -> str:
    raw = f"{prompts.PROMPT_VERSION}\n{model}\n{prompt}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _cached(cache: Path, prompt: str, model: str) -> str | None:
    path = cache / f"{_key(prompt, model)}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))["answer"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _ask(llm: LLM, cache: Path, prompt: str, model: str) -> str:
    hit = _cached(cache, prompt, model)
    if hit is not None:
        return hit
    answer = llm(prompt)
    cache.mkdir(parents=True, exist_ok=True)
    tmp = cache / f"{_key(prompt, model)}.json.tmp"
    tmp.write_text(json.dumps({"answer": str(answer)}, ensure_ascii=False), encoding="utf-8")
    tmp.replace(cache / f"{_key(prompt, model)}.json")
    return str(answer)


def _facts(row: dict) -> int:
    nb = row["neighbourhood"]
    return len(nb.get("entities") or []) + len(nb.get("relationships") or [])


def _one(row: dict, llm: LLM, model: str, cache: Path) -> dict:
    from artmind.extraction import parse_json_response

    out = {"chunk_id": row["chunk_id"], "doc_id": row.get("doc_id"), "domain": row.get("domain"),
           "text_sha": row["text_sha"], "facts": _facts(row)}
    written: list[str] = []
    if out["facts"]:
        try:
            written = prompts.parse_claims(parse_json_response(
                _ask(llm, cache, prompts.writer_prompt(render_facts(row["neighbourhood"])), model)))
        except Exception as exc:  # provider error; an unparseable answer is no claims
            return {**out, "failed": f"writer: {exc}"}
    try:
        judged = prompts.parse_judged(parse_json_response(
            _ask(llm, cache, prompts.judge_prompt(row["text"], written), model)))
    except Exception as exc:
        return {**out, "failed": f"judge: {exc}"}
    return {**out, **prompts.score_chunk(judged), "written": written, "judged": judged}


def run_check(rows: list[dict], *, llm: LLM, model: str, cache_dir: Path) -> dict:
    """`rows` are sampled chunks with their `neighbourhood` (sample.neighbourhood)."""
    chunks = [_one(r, llm, model, Path(cache_dir)) for r in rows]
    return {"model": model, "prompt_version": prompts.PROMPT_VERSION,
            "summary": prompts.summarise(chunks), "chunks": chunks}


def plan_check(rows: list[dict], *, model: str, cache_dir: Path) -> dict:
    """What a run would cost: uncached writer calls plus one judge call per chunk."""
    from artmind.topics.shape import estimate_cost

    chars, calls = [], 0
    for r in rows:
        if _facts(r):
            prompt = prompts.writer_prompt(render_facts(r["neighbourhood"]))
            if _cached(Path(cache_dir), prompt, model) is None:
                calls += 1
                chars.append(len(prompt))
        calls += 1
        chars.append(len(r["text"][:prompts.CHUNK_CHARS]) + WRITER_OUT_CHARS)
    return {"calls": calls, "model": model,
            "est_cost_usd": estimate_cost(chars, 0) if chars else None,
            "note": "judge calls are counted as uncached: their prompt depends on the writer's answer"}


def write_run(run: dict, directory: Path | None = None) -> Path:
    directory = Path(directory or runs_dir())
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{datetime.now().strftime('%Y%m%dT%H%M%S')}.json"
    path.write_text(json.dumps(run, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def load_run(path: Path) -> dict:
    try:
        run = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read run {path}: {exc}") from exc
    if not isinstance(run, dict):
        raise ValueError(f"cannot read run {path}: not an object")
    return run


def sample_shas(run: dict) -> set[str]:
    return {c["text_sha"] for c in run.get("chunks") or [] if isinstance(c, dict) and c.get("text_sha")}


def compare_runs(before: dict, after: dict) -> dict:
    """after - before for each share; None when either side has none."""
    b, a = before.get("summary") or {}, after.get("summary") or {}
    return {k: (round(a[k] - b[k], 4) if a.get(k) is not None and b.get(k) is not None else None)
            for k in ("claims", "roles", "dates")}
