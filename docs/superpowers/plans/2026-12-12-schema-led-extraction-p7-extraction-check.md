# Schema-led extraction P7: extraction check — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** a new `artmind extraction` command group that measures what extraction kept: `extraction drops`
summarises the drop log (what code rejected, per reason, as a share of items), and `extraction check`
runs the sampled reconstruction check (a model that never saw a chunk writes its claims from what was
extracted from it; a judge scores how many of the chunk's claims, roles and dates came back).

**Architecture:** one new package, `artmind/extraction_check/` (the name `artmind/extraction.py` is taken),
with four focused modules: `drops` (drop-log summary, no LLM), `sample` (eligible chunks and each chunk's
extracted neighbourhood, read from staging, no Neo4j), `prompts` (writer and judge prompts, parsing,
scoring; pure), `runner` (the calls, a cache, the run file, comparison). The CLI group in `artmind/cli.py`
is a thin layer over them. Everything reads staging (`KG_DIR/<domain>/<folder>/`) and the private log
folder (`LOGS_DIR`); nothing writes staging, the vault or the graph.

**Tech stack:** Python 3.14, Click, pytest (`uv run --group dev pytest`). The LLM is injected as a callable
in tests (the suite refuses `extraction.call_llm`, `test/conftest.py`).

**Spec:** `docs/superpowers/specs/2026-12-10-extraction-redesign-design.md` §6.8 (code checks and the drop
log) and §13 (verification: "Extraction recall" and "Drop log" rows, the reconstruction-check paragraph).
**Roadmap:** `docs/superpowers/plans/2026-12-11-schema-led-extraction-roadmap.md`, P7 row. **Study:**
`docs/kg-extraction-study/00-status.md` B9 (decided: a drop log on every ingest plus an on-demand sampled
reconstruction check, run like `retrieval eval`).

---

## Design notes (decided here, flagged to the user)

1. **The neighbourhood is read from staging, not Neo4j.** A chunk's extracted facts are the staged
   observations and relationships whose `chunk_id` is the chunk (checked on kgx_bank_a and kgx_bank_d:
   every staged observation and relationship names a chunk of its own folder). That is exactly what the
   graph holds *from this chunk* (its `EXTRACTED_FROM` observations), without the facts other chunks add
   to the same entity, which would inflate recall. It also makes the check hermetic, cheap and identical
   for an open-mode vault ("today") and a linking-mode vault ("v2"), which §13 compares. Spec §13 says
   "from its graph neighbourhood"; staging was confirmed by the user on 2026-12-12. Loss at commit or
   projection is a separate measure (`review sample` reports it), not this one.
2. **What the writer sees.** Per entity: class, name, type, date and precision, `description`, declared
   property values (every key not `_`-prefixed and not in `observations.OBSERVATION_OWN_KEYS`), and
   `[inferred]` when `_derivation` is `inferred`. Per relationship: source name, relationship name, target
   name, role, `[inferred]`. **Never `context`** (it is a sentence quoted from the chunk; showing it would
   leak the text). Values are capped at 200 characters.
3. **Two calls per chunk.** The writer (sees only the facts) writes claims; the judge (sees the chunk text
   and those claims) lists the chunk's own claims and marks each recovered `yes` / `partial` / `no`, and
   for a claim that names a role (who did it, where) or a date, whether that role or date was recovered.
   Shares per chunk: claims `(yes + 0.5 × partial) / n`; roles and dates `recovered / present` (None when
   the chunk has none). The run's summary is the mean of the chunk shares that are not None (macro), plus
   the raw counts.
4. **Comparing two vaults.** Chunk ids differ between vaults, chunk text does not when both chunked the
   same note. Every run records each chunk's `text_sha` (sha256 of the stripped text, 16 hex);
   `--sampleFrom RUN` samples only chunks whose `text_sha` is in that run, so "today vs v2" scores the same
   chunks. `--compare RUN` prints the summary difference.
5. **Privacy.** Chunk text goes to the configured provider (judge call; the writer's facts are derived
   from it too). The run file (`logs/extraction-check/<timestamp>.json`) holds claims and is private, like
   `retrieval eval` runs. Stdout carries ids, counts and shares only. The drop summary prints counts,
   shares and folder names; item text (names the model wrote) only with `--samples N`.
6. **Not a write command.** `extraction check` writes only its own run file and cache under `logs/`, like
   `retrieval eval`, so it is not in `WRITE_COMMANDS`. It still takes `--dryRun` (sample, call count,
   cost estimate, no call), because it spends money; the file writes live in `runner.py`, so the contract
   scan (`test_a_command_that_writes_is_declared`) does not see them in the callback.
7. **Adjusting reasons.** `downgraded`, `undeclared_type`, `undeclared_property` and `bad_value` change an
   item and keep it (spec §6.8). They are reported with `effect: "adjusted"` and not counted as removed
   items. Every other reason removed an item. The share of a reason is `count / items`, where `items` =
   kept observations + kept relationships + removed items. A reason above 5 % of items is listed in
   `over_threshold` and warned about (spec §13: "no reason above 5 % of items without explanation").
8. **Open-mode domains.** Only linking mode writes `drops.json` (`ingest._write_drops` runs when
   `linking`). A domain whose schema is not `extraction: linking` is reported with `mode: "open"` and a
   warning; the reconstruction check runs on it normally (that is "today").

## File structure

| File | Responsibility |
|---|---|
| Create `artmind/extraction_check/__init__.py` | Package docstring only. |
| Create `artmind/extraction_check/drops.py` | `summarise_drops`: drop-log summary for a domain family. |
| Create `artmind/extraction_check/sample.py` | `eligible_chunks`, `pick`, `neighbourhood`, `render_facts`. |
| Create `artmind/extraction_check/prompts.py` | Prompts, `parse_claims`, `parse_judged`, `score_chunk`, `summarise`. |
| Create `artmind/extraction_check/runner.py` | `plan_check`, `run_check`, cache, `write_run`, `load_run`, `compare_runs`. |
| Modify `artmind/cli.py` | `extraction` group with `drops` and `check`; `COMMAND_GROUPS` "Ingestion" entry. |
| Create `test/test_extraction_drops.py`, `test/test_extraction_sample.py`, `test/test_extraction_prompts.py`, `test/test_extraction_runner.py`, `test/test_extraction_cli.py` | Tests, one per module plus the CLI. |
| Modify `CLAUDE.md`, `artmind/skills/artmind-ingestion-helper/SKILL.md`, `justfile`, the roadmap, `docs/kg-extraction-study/00-status.md` | Docs (Task 6). |

All test text is invented (people "Dana Ortiz", "Lee Park", system "Acme Ledger"). Never copy text from a
private vault.

---

### Task 1: Drop-log summary (`drops.py`)

**Files:**
- Create: `artmind/extraction_check/__init__.py`, `artmind/extraction_check/drops.py`
- Test: `test/test_extraction_drops.py`

- [ ] **Step 1: Write the failing tests**

```python
# test/test_extraction_drops.py
import json
from pathlib import Path

from artmind.extraction_check.drops import ADJUSTING, WARN_SHARE, summarise_drops


def _stage(kg: Path, domain: str, folder: str, observations: int, relationships: int, *, table=False):
    d = kg / domain / folder
    d.mkdir(parents=True)
    (d / "observations.json").write_text(json.dumps([{"id": f"o{i}"} for i in range(observations)]))
    (d / "relationships.json").write_text(json.dumps([{"rel_type": "R"} for _ in range(relationships)]))
    (d / "document.json").write_text(json.dumps({"source_kind": "table"} if table else {"name": folder}))


def _drops(logs: Path, domain: str, folder: str, items: list[tuple[str, str]]):
    d = logs / "extraction-debug" / domain / folder
    d.mkdir(parents=True)
    counts: dict = {}
    for reason, _ in items:
        counts[reason] = counts.get(reason, 0) + 1
    d.joinpath("drops.json").write_text(json.dumps(
        {"counts": counts, "items": [{"reason": r, "item": i} for r, i in items]}))


def _linking(domain):
    return "linking"


def test_counts_shares_and_documents_per_reason(tmp_path):
    kg, logs = tmp_path / "kg", tmp_path / "logs"
    _stage(kg, "cases", "a~1", observations=6, relationships=2)
    _stage(kg, "cases", "b~2", observations=1, relationships=0)
    _drops(logs, "cases", "a~1", [("undeclared_relationship", "PERSON-OWNS-SYSTEM"), ("downgraded", "x")])
    _drops(logs, "cases", "b~2", [("undeclared_relationship", "TEAM-RUNS-CASE")])

    out = summarise_drops("cases", kg_dir=kg, logs_dir=logs, mode_of=_linking)

    # items = kept 9 + removed 2 (downgraded adjusts, it removes nothing)
    assert out["items"] == 11
    assert out["dropped"] == 2 and out["adjusted"] == 1
    by = {r["reason"]: r for r in out["reasons"]}
    assert by["undeclared_relationship"] == {"reason": "undeclared_relationship", "count": 2,
                                             "share": round(2 / 11, 4), "effect": "dropped", "documents": 2}
    assert by["downgraded"]["effect"] == "adjusted" and by["downgraded"]["documents"] == 1
    assert [r["reason"] for r in out["reasons"]] == ["undeclared_relationship", "downgraded"]  # by count
    assert out["domains"] == [{"domain": "cases", "mode": "linking", "documents": 2, "logged": 2,
                               "kept": {"observations": 7, "relationships": 2}, "dropped": 2, "adjusted": 1}]


def test_item_text_only_with_samples(tmp_path):
    kg, logs = tmp_path / "kg", tmp_path / "logs"
    _stage(kg, "cases", "a~1", observations=1, relationships=0)
    _drops(logs, "cases", "a~1", [("bad_link", "C9"), ("bad_link", "C8"), ("bad_link", "C7")])

    plain = summarise_drops("cases", kg_dir=kg, logs_dir=logs, mode_of=_linking)
    assert "samples" not in plain["reasons"][0]

    two = summarise_drops("cases", kg_dir=kg, logs_dir=logs, mode_of=_linking, samples=2)
    assert two["reasons"][0]["samples"] == [{"folder": "a~1", "item": "C9"}, {"folder": "a~1", "item": "C8"}]


def test_over_threshold_warns(tmp_path):
    kg, logs = tmp_path / "kg", tmp_path / "logs"
    _stage(kg, "cases", "a~1", observations=9, relationships=0)
    _drops(logs, "cases", "a~1", [("unlinked_endpoint", "of 3")])  # 1 / 10 = 10 %

    out = summarise_drops("cases", kg_dir=kg, logs_dir=logs, mode_of=_linking)

    assert out["over_threshold"] == ["unlinked_endpoint"]
    assert any("unlinked_endpoint" in w and "5 %" in w for w in out["warnings"])
    assert WARN_SHARE == 0.05


def test_family_children_tables_scratch_and_open_mode(tmp_path):
    kg, logs = tmp_path / "kg", tmp_path / "logs"
    _stage(kg, "bank", "root~1", observations=1, relationships=0)
    _stage(kg, "bank.cases", "a~1", observations=2, relationships=1)
    _stage(kg, "bank.cases", "rows~1", observations=50, relationships=0, table=True)  # table2graph: skipped
    (kg / "bank.cases" / "a~1.artmind-tmp").mkdir()  # scratch sibling: skipped
    _stage(kg, "banking", "other~1", observations=5, relationships=0)  # not in the family
    modes = {"bank": "open", "bank.cases": "linking"}

    out = summarise_drops("bank", kg_dir=kg, logs_dir=logs, mode_of=modes.get)

    assert [d["domain"] for d in out["domains"]] == ["bank", "bank.cases"]
    assert out["domains"][1]["documents"] == 1 and out["domains"][1]["logged"] == 0
    assert out["items"] == 4 and out["reasons"] == [] and out["over_threshold"] == []
    assert any(w.startswith("bank: extracts in open mode") for w in out["warnings"])


def test_nothing_staged(tmp_path):
    out = summarise_drops("ghost", kg_dir=tmp_path / "kg", logs_dir=tmp_path / "logs", mode_of=_linking)
    assert out["items"] == 0 and out["domains"] == [] and out["reasons"] == []
    assert out["warnings"] == ["ghost: nothing staged"]


def test_unreadable_drops_file_is_warned_and_skipped(tmp_path):
    kg, logs = tmp_path / "kg", tmp_path / "logs"
    _stage(kg, "cases", "a~1", observations=1, relationships=0)
    bad = logs / "extraction-debug" / "cases" / "a~1"
    bad.mkdir(parents=True)
    (bad / "drops.json").write_text("{not json")

    out = summarise_drops("cases", kg_dir=kg, logs_dir=logs, mode_of=_linking)

    assert out["reasons"] == [] and out["domains"][0]["logged"] == 0
    assert any("a~1" in w and "unreadable" in w for w in out["warnings"])


def test_adjusting_set_matches_spec():
    assert ADJUSTING == {"downgraded", "undeclared_type", "undeclared_property", "bad_value"}
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --group dev pytest test/test_extraction_drops.py -v`
Expected: FAIL, `ModuleNotFoundError: No module named 'artmind.extraction_check'`.

- [ ] **Step 3: Implement**

```python
# artmind/extraction_check/__init__.py
"""The extraction check (spec 2026-12-10 §6.8, §13): the drop-log summary (`drops`) and the
sampled reconstruction check (`sample`, `prompts`, `runner`). Reads staging and `logs/` only."""
```

```python
# artmind/extraction_check/drops.py
"""Drop-log summary (spec 2026-12-10 §6.8, §13 "Drop log").

Reads `LOGS_DIR/extraction-debug/<domain>/<folder>/drops.json` (written by `ingest._write_drops`
in linking mode) and the staged folders `KG_DIR/<domain>/<folder>/` of a domain and its dotted
children. No Neo4j, no LLM, no writes. Prints counts, shares and folder names; the items the
model wrote (names from the corpus) only when `samples` asks for them.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Callable
from pathlib import Path

from artmind.atomic_dir import is_scratch

#: Reasons that change an item and keep it (spec §6.8): not counted as removed items.
ADJUSTING = frozenset({"downgraded", "undeclared_type", "undeclared_property", "bad_value"})
#: Spec §13: a reason above this share of items needs an explanation.
WARN_SHARE = 0.05


def _read(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def family_domains(kg_dir: Path, domain: str) -> list[str]:
    """`domain` and its dotted children that have a staging directory, sorted."""
    kg_dir = Path(kg_dir)
    if not kg_dir.is_dir():
        return []
    return sorted(p.name for p in kg_dir.iterdir()
                  if p.is_dir() and (p.name == domain or p.name.startswith(domain + ".")))


def document_folders(domain_dir: Path) -> list[Path]:
    """Staged document folders: not scratch siblings, not table2graph folders."""
    out = []
    for p in sorted(domain_dir.iterdir()):
        if not p.is_dir() or is_scratch(p):
            continue
        doc = _read(p / "document.json")
        if isinstance(doc, dict) and doc.get("source_kind") == "table":
            continue
        out.append(p)
    return out


def extraction_mode_of(domain: str) -> str:
    """The domain's own schema's `extraction:` mode (`open` when absent)."""
    from artmind import temporal
    from artmind.schema_validate import extraction_mode

    return extraction_mode(temporal.load_schema(domain))


def summarise_drops(domain: str, *, kg_dir: Path, logs_dir: Path,
                    mode_of: Callable[[str], str | None] | None = None, samples: int = 0) -> dict:
    mode_of = mode_of or extraction_mode_of
    kg_dir, logs_dir = Path(kg_dir), Path(logs_dir)
    warnings: list[str] = []
    per_domain: list[dict] = []
    counts: Counter = Counter()
    docs_with: dict[str, set] = defaultdict(set)
    picked: dict[str, list] = defaultdict(list)
    kept_total = 0
    for name in family_domains(kg_dir, domain):
        mode = mode_of(name) or "open"
        if mode != "linking":
            warnings.append(f"{name}: extracts in open mode; only linking mode logs drops (spec §6.8)")
        row = {"domain": name, "mode": mode, "documents": 0, "logged": 0,
               "kept": {"observations": 0, "relationships": 0}, "dropped": 0, "adjusted": 0}
        for folder in document_folders(kg_dir / name):
            row["documents"] += 1
            obs = _read(folder / "observations.json")
            rels = _read(folder / "relationships.json")
            row["kept"]["observations"] += len(obs) if isinstance(obs, list) else 0
            row["kept"]["relationships"] += len(rels) if isinstance(rels, list) else 0
            path = logs_dir / "extraction-debug" / name / folder.name / "drops.json"
            if not path.is_file():
                continue
            log = _read(path)
            if not isinstance(log, dict):
                warnings.append(f"{name}/{folder.name}: drops.json unreadable, skipped")
                continue
            row["logged"] += 1
            for reason, n in (log.get("counts") or {}).items():
                n = int(n)
                counts[reason] += n
                docs_with[reason].add(f"{name}/{folder.name}")
                row["adjusted" if reason in ADJUSTING else "dropped"] += n
            for item in log.get("items") or []:
                reason = item.get("reason") if isinstance(item, dict) else None
                if samples and reason and len(picked[reason]) < samples:
                    picked[reason].append({"folder": folder.name, "item": item.get("item")})
        kept_total += row["kept"]["observations"] + row["kept"]["relationships"]
        per_domain.append(row)
    if not per_domain:
        warnings.append(f"{domain}: nothing staged")
    dropped = sum(n for r, n in counts.items() if r not in ADJUSTING)
    adjusted = sum(n for r, n in counts.items() if r in ADJUSTING)
    items = kept_total + dropped
    reasons = []
    for reason, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        entry = {"reason": reason, "count": n, "share": round(n / items, 4) if items else None,
                 "effect": "adjusted" if reason in ADJUSTING else "dropped",
                 "documents": len(docs_with[reason])}
        if samples:
            entry["samples"] = picked[reason]
        reasons.append(entry)
    over = [r["reason"] for r in reasons if r["share"] is not None and r["share"] > WARN_SHARE]
    for r in reasons:
        if r["reason"] in over:
            warnings.append(f"{r['reason']}: {r['share']:.1%} of items, above 5 % (spec §13: explain it)")
    return {"domain": domain, "domains": per_domain, "items": items, "dropped": dropped,
            "adjusted": adjusted, "reasons": reasons, "over_threshold": over, "warnings": warnings}
```

- [ ] **Step 4: Run the tests**

Run: `uv run --group dev pytest test/test_extraction_drops.py -v`
Expected: PASS (7 tests).

- [ ] **Step 5: Commit**

```bash
git add artmind/extraction_check/__init__.py artmind/extraction_check/drops.py test/test_extraction_drops.py
git commit -m "feat(extraction): drop-log summary per reason and share of items"
```

---

### Task 2: Eligible chunks and their extracted neighbourhood (`sample.py`)

**Files:**
- Create: `artmind/extraction_check/sample.py`
- Test: `test/test_extraction_sample.py`

- [ ] **Step 1: Write the failing tests**

```python
# test/test_extraction_sample.py
import json
from pathlib import Path

from artmind.extraction_check.sample import (MIN_CHARS, eligible_chunks, neighbourhood, pick,
                                             render_facts, text_sha)

TEXT = ("Dana Ortiz restarted the Acme Ledger batch on 3 March 2026 after the overnight run failed. "
        "Lee Park, who owns the reconciliation team, signed off the rerun the same morning. ") * 2


def _stage(kg: Path, domain: str, folder: str, chunks: list[dict], obs=(), rels=(), *, table=False):
    d = kg / domain / folder
    d.mkdir(parents=True)
    (d / "chunks.json").write_text(json.dumps(chunks))
    (d / "observations.json").write_text(json.dumps(list(obs)))
    (d / "relationships.json").write_text(json.dumps(list(rels)))
    (d / "document.json").write_text(json.dumps({"source_kind": "table"} if table else {"name": folder}))
    return d


def test_eligible_chunks_skip_short_tables_and_chunks_only(tmp_path):
    kg = tmp_path / "kg"
    _stage(kg, "ops", "a~1", [{"id": "c1", "doc_id": "d1", "text": TEXT},
                              {"id": "c2", "doc_id": "d1", "text": "too short"}])
    _stage(kg, "ops", "t~1", [{"id": "c3", "doc_id": "d3", "text": TEXT}], table=True)
    _stage(kg, "ops.notes", "n~1", [{"id": "c4", "doc_id": "d4", "text": TEXT}])
    _stage(kg, "ops.raw", "r~1", [{"id": "c5", "doc_id": "d5", "text": TEXT}])

    rows = eligible_chunks("ops", kg_dir=kg, graph_extraction=lambda d: d != "ops.raw")

    assert [r["chunk_id"] for r in rows] == ["c1", "c4"]
    assert rows[0] == {"chunk_id": "c1", "doc_id": "d1", "domain": "ops", "folder": str(kg / "ops" / "a~1"),
                       "text": TEXT, "text_sha": text_sha(TEXT)}
    assert MIN_CHARS == 200


def test_text_sha_ignores_surrounding_whitespace():
    assert text_sha("  abc \n") == text_sha("abc") and len(text_sha("abc")) == 16


def test_pick_is_seeded_and_can_follow_an_earlier_run():
    rows = [{"chunk_id": f"c{i}", "text_sha": f"s{i}"} for i in range(10)]
    assert pick(rows, 3, seed=7) == pick(list(reversed(rows)), 3, seed=7)
    assert len(pick(rows, 30, seed=0)) == 10
    assert [r["chunk_id"] for r in pick(rows, 5, seed=0, only_shas={"s2", "s9"})] == ["c2", "c9"]


def test_neighbourhood_is_this_chunks_facts_only(tmp_path):
    folder = _stage(tmp_path / "kg", "ops", "a~1", [{"id": "c1", "doc_id": "d1", "text": TEXT}],
                    obs=[{"chunk_id": "c1", "name": "Dana Ortiz", "entity_class": "PERSON"},
                         {"chunk_id": "c2", "name": "Other", "entity_class": "PERSON"}],
                    rels=[{"chunk_id": "c1", "source_name": "Dana Ortiz", "rel_type": "ACTED_BY",
                           "target_name": "Ledger rerun"},
                          {"chunk_id": "c2", "source_name": "x", "rel_type": "R", "target_name": "y"}])

    nb = neighbourhood(folder, "c1")

    assert [e["name"] for e in nb["entities"]] == ["Dana Ortiz"]
    assert [r["source_name"] for r in nb["relationships"]] == ["Dana Ortiz"]


def test_render_facts_shows_graph_facts_and_never_context():
    nb = {"entities": [
              {"name": "Ledger rerun", "entity_class": "INCIDENT_EVENT", "type": "remediation",
               "_valid_from": "2026-03-03T00:00:00", "_valid_precision": "day", "_derivation": "stated",
               "context": "Dana Ortiz restarted the Acme Ledger batch", "description": "A rerun of the batch.",
               "outcome": "succeeded", "_domain": "ops", "id": "o1", "chunk_id": "c1", "doc_id": "d1"},
              {"name": "Lee Park", "entity_class": "PERSON", "_valid_precision": "none",
               "_derivation": "inferred", "note": "x" * 500}],
          "relationships": [
              {"source_name": "Ledger rerun", "rel_type": "ACTED_BY", "target_name": "Dana Ortiz",
               "role": "who", "_derivation": "stated", "context": "quoted sentence"},
              {"source_name": "Lee Park", "rel_type": "OWNS", "target_name": "reconciliation team",
               "_derivation": "inferred"}]}

    text = render_facts(nb)

    assert text.splitlines() == [
        'Entities:',
        '- INCIDENT_EVENT "Ledger rerun" (type: remediation); date 2026-03-03 (day); '
        'about: A rerun of the batch.; outcome: succeeded',
        '- PERSON "Lee Park"; note: ' + "x" * 200 + ' [inferred]',
        'Relationships:',
        '- "Ledger rerun" ACTED_BY "Dana Ortiz" (role: who)',
        '- "Lee Park" OWNS "reconciliation team" [inferred]',
    ]
    assert "restarted" not in text and "quoted sentence" not in text


def test_render_facts_empty():
    assert render_facts({"entities": [], "relationships": []}) == "(nothing was extracted from this chunk)"
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --group dev pytest test/test_extraction_sample.py -v`
Expected: FAIL, `ModuleNotFoundError: No module named 'artmind.extraction_check.sample'`.

- [ ] **Step 3: Implement**

```python
# artmind/extraction_check/sample.py
"""Chunks the reconstruction check may sample, and what was extracted from each (design note 1).

A chunk's neighbourhood is the staged observations and relationships whose `chunk_id` is the
chunk: what the graph holds from this chunk, without what other chunks add to the same entity.
`render_facts` is the only text the writer model sees; it never includes `context` (a sentence
quoted from the chunk).
"""
from __future__ import annotations

import hashlib
import json
import random
from collections.abc import Callable
from pathlib import Path

from artmind.extraction_check.drops import document_folders, family_domains
from artmind.observations import OBSERVATION_OWN_KEYS, RESERVED_PREFIX

#: Chunks shorter than this carry too few claims to score (as `retrieval labels generate`).
MIN_CHARS = 200
#: Cap on one property value or description in the rendered facts.
VALUE_CHARS = 200


def _read(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def text_sha(text: str) -> str:
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()[:16]


def _graph_extraction(domain: str) -> bool:
    from artmind.schema_validate import domain_graph_extraction

    return domain_graph_extraction(domain)


def eligible_chunks(domain: str, *, kg_dir: Path,
                    graph_extraction: Callable[[str], bool] | None = None) -> list[dict]:
    """Every staged chunk of `domain` and its children with at least MIN_CHARS of text, sorted
    by chunk id. Table folders and chunks-only domains are skipped (nothing was extracted)."""
    graph_extraction = graph_extraction or _graph_extraction
    out = []
    for name in family_domains(kg_dir, domain):
        if not graph_extraction(name):
            continue
        for folder in document_folders(Path(kg_dir) / name):
            chunks = _read(folder / "chunks.json")
            for c in chunks if isinstance(chunks, list) else []:
                if not isinstance(c, dict):
                    continue
                text = c.get("text") or ""
                if len(text.strip()) < MIN_CHARS or not c.get("id"):
                    continue
                out.append({"chunk_id": c["id"], "doc_id": c.get("doc_id"), "domain": name,
                            "folder": str(folder), "text": text, "text_sha": text_sha(text)})
    return sorted(out, key=lambda r: r["chunk_id"])


def pick(rows: list[dict], count: int, seed: int, *, only_shas: set[str] | None = None) -> list[dict]:
    """A seeded sample of `count` rows (same seed and rows, same sample, whatever their order).
    `only_shas` keeps only chunks whose text an earlier run scored (design note 4)."""
    rows = sorted(rows, key=lambda r: r["chunk_id"])
    if only_shas is not None:
        rows = [r for r in rows if r["text_sha"] in only_shas]
    chosen = random.Random(seed).sample(rows, min(count, len(rows)))
    return sorted(chosen, key=lambda r: r["chunk_id"])


def neighbourhood(folder: Path, chunk_id: str) -> dict:
    obs = _read(Path(folder) / "observations.json")
    rels = _read(Path(folder) / "relationships.json")
    return {"entities": [o for o in (obs if isinstance(obs, list) else []) if o.get("chunk_id") == chunk_id],
            "relationships": [r for r in (rels if isinstance(rels, list) else []) if r.get("chunk_id") == chunk_id]}


def _cap(value) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text[:VALUE_CHARS]


def _inferred(item: dict) -> str:
    return " [inferred]" if item.get("_derivation") == "inferred" else ""


def _entity_line(e: dict) -> str:
    line = f'- {e.get("entity_class") or "ENTITY"} "{e.get("name")}"'
    if e.get("type"):
        line += f' (type: {e["type"]})'
    if e.get("_valid_from") and e.get("_valid_precision") not in (None, "none"):
        line += f'; date {str(e["_valid_from"])[:10]} ({e["_valid_precision"]})'
    if e.get("description"):
        line += f"; about: {_cap(e['description'])}"
    for key, value in e.items():
        if key.startswith(RESERVED_PREFIX) or key in OBSERVATION_OWN_KEYS or value in (None, "", [], {}):
            continue
        line += f"; {key}: {_cap(value)}"
    return line + _inferred(e)


def _relationship_line(r: dict) -> str:
    line = f'- "{r.get("source_name")}" {r.get("rel_type")} "{r.get("target_name")}"'
    if r.get("role"):
        line += f' (role: {r["role"]})'
    return line + _inferred(r)


def render_facts(nb: dict) -> str:
    entities, relationships = nb.get("entities") or [], nb.get("relationships") or []
    if not entities and not relationships:
        return "(nothing was extracted from this chunk)"
    lines = []
    if entities:
        lines += ["Entities:", *(_entity_line(e) for e in entities)]
    if relationships:
        lines += ["Relationships:", *(_relationship_line(r) for r in relationships)]
    return "\n".join(lines)
```

Note for the implementer: `OBSERVATION_OWN_KEYS` holds `type`, `description`, `context`, `name`, ids and
`aliases`, so the property loop skips them; `type` and `description` are rendered on purpose before it.
Check the expected line in `test_render_facts_shows_graph_facts_and_never_context` against
`observations._STRUCTURAL_KEYS` if it fails on a key order: properties follow the observation's own key
order.

- [ ] **Step 4: Run the tests**

Run: `uv run --group dev pytest test/test_extraction_sample.py -v`
Expected: PASS (6 tests).

- [ ] **Step 5: Commit**

```bash
git add artmind/extraction_check/sample.py test/test_extraction_sample.py
git commit -m "feat(extraction): sample staged chunks and render what was extracted from each"
```

---

### Task 3: Writer and judge prompts, parsing, scoring (`prompts.py`)

**Files:**
- Create: `artmind/extraction_check/prompts.py`
- Test: `test/test_extraction_prompts.py`

- [ ] **Step 1: Write the failing tests**

```python
# test/test_extraction_prompts.py
from artmind.extraction_check.prompts import (PROMPT_VERSION, judge_prompt, parse_claims, parse_judged,
                                              score_chunk, summarise, writer_prompt)


def test_writer_prompt_carries_facts_and_no_text_instruction():
    p = writer_prompt('Entities:\n- PERSON "Dana Ortiz"')
    assert 'PERSON "Dana Ortiz"' in p and "never saw" in p and '"claims"' in p


def test_judge_prompt_carries_chunk_and_numbered_claims():
    p = judge_prompt("Dana Ortiz restarted the batch.", ["Dana Ortiz restarted a batch."])
    assert "Dana Ortiz restarted the batch." in p and "1. Dana Ortiz restarted a batch." in p
    assert '"recovered"' in p and '"role"' in p and '"date"' in p


def test_judge_prompt_with_no_claims():
    assert "(none)" in judge_prompt("Some text.", [])


def test_parse_claims_accepts_list_or_object_and_drops_blanks():
    assert parse_claims({"claims": ["a", " ", "b", 3]}) == ["a", "b", "3"]
    assert parse_claims(["a"]) == ["a"]
    assert parse_claims("nonsense") == []


def test_parse_judged_normalises():
    raw = {"claims": [
        {"claim": "Dana restarted the batch", "recovered": "YES",
         "role": {"present": True, "recovered": True}, "date": {"present": True, "recovered": False}},
        {"claim": "Lee signed off", "recovered": "maybe"},
        "junk",
        {"claim": "", "recovered": "yes"}]}
    assert parse_judged(raw) == [
        {"claim": "Dana restarted the batch", "recovered": "yes",
         "role": {"present": True, "recovered": True}, "date": {"present": True, "recovered": False}},
        {"claim": "Lee signed off", "recovered": "no",
         "role": {"present": False, "recovered": False}, "date": {"present": False, "recovered": False}}]


def test_parse_judged_rejects_a_non_answer():
    import pytest

    with pytest.raises(ValueError):
        parse_judged({"something": 1})


def _c(rec, role=None, date=None):
    return {"claim": "c", "recovered": rec,
            "role": {"present": role is not None, "recovered": bool(role)},
            "date": {"present": date is not None, "recovered": bool(date)}}


def test_score_chunk():
    s = score_chunk([_c("yes", role=True), _c("partial", date=False), _c("no", role=False), _c("yes")])
    assert s == {"claims": 4, "claims_share": round((2 + 0.5) / 4, 4),
                 "roles": 2, "roles_share": 0.5, "dates": 1, "dates_share": 0.0}


def test_score_chunk_without_roles_or_dates():
    s = score_chunk([_c("yes")])
    assert s["roles_share"] is None and s["dates_share"] is None
    assert score_chunk([])["claims_share"] is None


def test_summarise_is_the_mean_of_known_shares():
    chunks = [{"claims_share": 1.0, "roles_share": None, "dates_share": 0.5, "claims": 2, "roles": 0, "dates": 2},
              {"claims_share": 0.5, "roles_share": 1.0, "dates_share": None, "claims": 4, "roles": 1, "dates": 0},
              {"failed": "writer: timeout"}]
    assert summarise(chunks) == {"chunks_scored": 2, "failed": 1, "claims": 0.75, "roles": 1.0,
                                 "dates": 0.5, "counts": {"claims": 6, "roles": 1, "dates": 2}}
    assert PROMPT_VERSION == 1
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --group dev pytest test/test_extraction_prompts.py -v`
Expected: FAIL, `ModuleNotFoundError`.

- [ ] **Step 3: Implement**

```python
# artmind/extraction_check/prompts.py
"""Prompts, parsing and scoring for the reconstruction check (spec 2026-12-10 §13, design note 3).

The writer sees only the facts extracted from a chunk; the judge sees the chunk text and the
writer's claims. Pure functions: no I/O, no LLM.
"""
from __future__ import annotations

#: Part of every cache key; bump when a prompt or the answer shape changes.
PROMPT_VERSION = 1
#: Cap on the chunk text the judge reads.
CHUNK_CHARS = 12000

WRITER_PROMPT = """You are given facts that a knowledge graph holds about one passage of a document.
You never saw the passage. Write, from these facts only, the plain statements the passage most
likely made: one statement per claim, each a short sentence. Say who did what, where and when
whenever the facts say so. Do not invent anything the facts do not support. A fact marked
[inferred] was not said in the passage; write it as a likely statement anyway.

Facts:
{facts}

Answer with JSON only: {{"claims": ["...", "..."]}}"""

JUDGE_PROMPT = """You compare a passage with statements someone wrote without seeing it.

1. List the passage's own factual claims: each thing it says happened, is, or was decided, as a
   short sentence. Skip headings, greetings and filler.
2. For each passage claim, say whether the statements recover it: "yes" (the same claim),
   "partial" (part of it, or less precisely), "no" (missing or contradicted).
3. For each passage claim, say whether it names a role (who did it or took part, where it
   happened) and, if so, whether the statements name the same one; and whether it carries a date or
   time and, if so, whether the statements carry the same date.

Passage:
{text}

Statements:
{claims}

Answer with JSON only:
{{"claims": [{{"claim": "...", "recovered": "yes|partial|no",
  "role": {{"present": true, "recovered": false}},
  "date": {{"present": false, "recovered": false}}}}]}}"""


def writer_prompt(facts: str) -> str:
    return WRITER_PROMPT.format(facts=facts)


def judge_prompt(text: str, claims: list[str]) -> str:
    listed = "\n".join(f"{i}. {c}" for i, c in enumerate(claims, 1)) or "(none)"
    return JUDGE_PROMPT.format(text=text[:CHUNK_CHARS], claims=listed)


def parse_claims(parsed) -> list[str]:
    items = parsed.get("claims") if isinstance(parsed, dict) else parsed
    if not isinstance(items, list):
        return []
    return [str(c).strip() for c in items if str(c).strip()]


def _flag(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    present = raw.get("present") is True
    return {"present": present, "recovered": present and raw.get("recovered") is True}


def parse_judged(parsed) -> list[dict]:
    """The judge's claims, normalised; ValueError when the answer has no `claims` list."""
    items = parsed.get("claims") if isinstance(parsed, dict) else None
    if not isinstance(items, list):
        raise ValueError("judge answer has no claims list")
    out = []
    for item in items:
        if not isinstance(item, dict) or not str(item.get("claim") or "").strip():
            continue
        rec = str(item.get("recovered") or "").strip().lower()
        out.append({"claim": str(item["claim"]).strip(),
                    "recovered": rec if rec in ("yes", "partial", "no") else "no",
                    "role": _flag(item.get("role")), "date": _flag(item.get("date"))})
    return out


def _share(hit: float, n: int) -> float | None:
    return round(hit / n, 4) if n else None


def score_chunk(judged: list[dict]) -> dict:
    n = len(judged)
    hit = sum(1.0 if c["recovered"] == "yes" else 0.5 if c["recovered"] == "partial" else 0.0 for c in judged)
    roles = [c["role"] for c in judged if c["role"]["present"]]
    dates = [c["date"] for c in judged if c["date"]["present"]]
    return {"claims": n, "claims_share": _share(hit, n),
            "roles": len(roles), "roles_share": _share(sum(r["recovered"] for r in roles), len(roles)),
            "dates": len(dates), "dates_share": _share(sum(d["recovered"] for d in dates), len(dates))}


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 4) if values else None


def summarise(chunks: list[dict]) -> dict:
    """Macro means of the per-chunk shares that are not None; failed chunks are counted apart."""
    scored = [c for c in chunks if "failed" not in c]
    return {"chunks_scored": len(scored), "failed": len(chunks) - len(scored),
            "claims": _mean([c["claims_share"] for c in scored if c["claims_share"] is not None]),
            "roles": _mean([c["roles_share"] for c in scored if c["roles_share"] is not None]),
            "dates": _mean([c["dates_share"] for c in scored if c["dates_share"] is not None]),
            "counts": {k: sum(c[k] for c in scored) for k in ("claims", "roles", "dates")}}
```

- [ ] **Step 4: Run the tests**

Run: `uv run --group dev pytest test/test_extraction_prompts.py -v`
Expected: PASS (10 tests).

- [ ] **Step 5: Commit**

```bash
git add artmind/extraction_check/prompts.py test/test_extraction_prompts.py
git commit -m "feat(extraction): reconstruction writer/judge prompts and recall scoring"
```

---

### Task 4: The runner (`runner.py`): plan, calls, cache, run file, comparison

**Files:**
- Create: `artmind/extraction_check/runner.py`
- Test: `test/test_extraction_runner.py`

- [ ] **Step 1: Write the failing tests**

```python
# test/test_extraction_runner.py
import json

import pytest

from artmind.extraction_check import runner
from artmind.extraction_check.sample import text_sha

TEXT = "Dana Ortiz restarted the Acme Ledger batch on 3 March 2026. " * 5


def _row(cid="c1", text=TEXT, entities=None):
    return {"chunk_id": cid, "doc_id": "d1", "domain": "ops", "folder": "/unused", "text": text,
            "text_sha": text_sha(text),
            "neighbourhood": {"entities": entities if entities is not None else
                              [{"name": "Dana Ortiz", "entity_class": "PERSON"}], "relationships": []}}


JUDGED = {"claims": [{"claim": "Dana Ortiz restarted the batch", "recovered": "yes",
                      "role": {"present": True, "recovered": True},
                      "date": {"present": True, "recovered": False}}]}


class FakeLLM:
    def __init__(self, fail_on=None):
        self.prompts, self.fail_on = [], fail_on

    def __call__(self, prompt):
        self.prompts.append(prompt)
        if self.fail_on and self.fail_on in prompt:
            raise RuntimeError("provider down")
        if "never saw the passage" in prompt:
            return json.dumps({"claims": ["Dana Ortiz restarted a batch."]})
        return json.dumps(JUDGED)


def test_two_calls_per_chunk_and_the_writer_never_sees_the_text(tmp_path):
    llm = FakeLLM()
    run = runner.run_check([_row()], llm=llm, model="m1", cache_dir=tmp_path / "cache")

    writer, judge = llm.prompts
    assert "restarted the Acme Ledger" not in writer and 'PERSON "Dana Ortiz"' in writer
    assert "restarted the Acme Ledger" in judge and "1. Dana Ortiz restarted a batch." in judge
    chunk = run["chunks"][0]
    assert chunk["chunk_id"] == "c1" and chunk["text_sha"] == text_sha(TEXT) and chunk["facts"] == 1
    assert chunk["claims_share"] == 1.0 and chunk["roles_share"] == 1.0 and chunk["dates_share"] == 0.0
    assert chunk["written"] == ["Dana Ortiz restarted a batch."] and chunk["judged"][0]["recovered"] == "yes"
    assert run["summary"]["claims"] == 1.0 and run["model"] == "m1"
    assert run["prompt_version"] == 1


def test_answers_are_cached_by_prompt_and_model(tmp_path):
    first = FakeLLM()
    runner.run_check([_row()], llm=first, model="m1", cache_dir=tmp_path / "cache")
    again = FakeLLM()
    runner.run_check([_row()], llm=again, model="m1", cache_dir=tmp_path / "cache")
    other = FakeLLM()
    runner.run_check([_row()], llm=other, model="m2", cache_dir=tmp_path / "cache")
    assert len(first.prompts) == 2 and again.prompts == [] and len(other.prompts) == 2


def test_a_failed_call_fails_the_chunk_not_the_run(tmp_path):
    llm = FakeLLM(fail_on="never saw the passage")
    run = runner.run_check([_row("c1"), _row("c2", text=TEXT + "x")], llm=llm, model="m",
                           cache_dir=tmp_path / "cache")
    assert [c.get("failed") for c in run["chunks"]] == ["writer: provider down", "writer: provider down"]
    assert run["summary"]["failed"] == 2 and run["summary"]["claims"] is None


def test_an_unparseable_judge_answer_fails_the_chunk(tmp_path):
    def llm(prompt):
        return json.dumps({"claims": ["x"]}) if "never saw the passage" in prompt else "no json at all"
    run = runner.run_check([_row()], llm=llm, model="m", cache_dir=tmp_path / "cache")
    assert run["chunks"][0]["failed"].startswith("judge:")


def test_nothing_extracted_still_asks_the_judge(tmp_path):
    llm = FakeLLM()
    runner.run_check([_row(entities=[])], llm=llm, model="m", cache_dir=tmp_path / "cache")
    assert len(llm.prompts) == 1 and "(none)" in llm.prompts[0]


def test_plan_counts_uncached_calls_and_cost(tmp_path):
    rows = [_row("c1"), _row("c2", text=TEXT + "y")]
    plan = runner.plan_check(rows, model="m1", cache_dir=tmp_path / "cache")
    assert plan == {"calls": 4, "model": "m1", "est_cost_usd": plan["est_cost_usd"],
                    "note": "judge calls are counted as uncached: their prompt depends on the writer's answer"}
    assert plan["est_cost_usd"] > 0


def test_write_load_and_compare_runs(tmp_path):
    before = {"summary": {"claims": 0.5, "roles": None, "dates": 0.4, "chunks_scored": 2}}
    after = {"summary": {"claims": 0.75, "roles": 0.6, "dates": 0.4, "chunks_scored": 3}}
    path = runner.write_run(after, tmp_path)
    assert path.parent == tmp_path and runner.load_run(path) == after
    assert runner.compare_runs(before, after) == {"claims": 0.25, "roles": None, "dates": 0.0}
    with pytest.raises(ValueError):
        runner.load_run(tmp_path / "missing.json")


def test_sample_shas_of_a_run(tmp_path):
    path = runner.write_run({"chunks": [{"text_sha": "a"}, {"text_sha": "b"}, {}]}, tmp_path)
    assert runner.sample_shas(runner.load_run(path)) == {"a", "b"}
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --group dev pytest test/test_extraction_runner.py -v`
Expected: FAIL, `ImportError: cannot import name 'runner'`.

- [ ] **Step 3: Implement**

```python
# artmind/extraction_check/runner.py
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
```

- [ ] **Step 4: Run the tests**

Run: `uv run --group dev pytest test/test_extraction_runner.py -v`
Expected: PASS (8 tests). If `test_a_failed_call_fails_the_chunk_not_the_run` sees `judge:` instead of
`writer:`, the writer's exception was swallowed by `parse_json_response`: the `try` must wrap `_ask`.

- [ ] **Step 5: Commit**

```bash
git add artmind/extraction_check/runner.py test/test_extraction_runner.py
git commit -m "feat(extraction): reconstruction runner with cache, run file and comparison"
```

---

### Task 5: The `artmind extraction` group (`drops`, `check`)

**Files:**
- Modify: `artmind/cli.py` (new group after the `retrieval` group, before `# ── artmind docs`; `COMMAND_GROUPS`
  "Ingestion" entry at the `{"name": "Ingestion", "commands": ["ingest", "preprocess"]}` line, and a new
  `"artmind extraction"` entry beside `"artmind retrieval"`)
- Test: `test/test_extraction_cli.py`

- [ ] **Step 1: Write the failing tests**

```python
# test/test_extraction_cli.py
import json

import paths
from click.testing import CliRunner

from artmind import cli_conventions as cc
from artmind.cli import cli
from artmind.extraction_check import runner

TEXT = ("Dana Ortiz restarted the Acme Ledger batch on 3 March 2026 after the overnight run failed. "
        "Lee Park signed off the rerun the same morning. ") * 2


def _vault(tmp_path, monkeypatch):
    kg, logs = tmp_path / "kg", tmp_path / "logs"
    d = kg / "ops" / "a~1"
    d.mkdir(parents=True)
    (d / "chunks.json").write_text(json.dumps([{"id": "c1", "doc_id": "d1", "text": TEXT}]))
    (d / "observations.json").write_text(json.dumps([{"chunk_id": "c1", "name": "Dana Ortiz",
                                                       "entity_class": "PERSON"}]))
    (d / "relationships.json").write_text("[]")
    (d / "document.json").write_text("{}")
    dl = logs / "extraction-debug" / "ops" / "a~1"
    dl.mkdir(parents=True)
    (dl / "drops.json").write_text(json.dumps({"counts": {"bad_link": 1},
                                               "items": [{"reason": "bad_link", "item": "C4"}]}))
    monkeypatch.setattr(paths, "KG_DIR", kg)
    monkeypatch.setattr(paths, "LOGS_DIR", logs)
    monkeypatch.setattr("artmind.extraction_check.drops.extraction_mode_of", lambda d: "linking")
    monkeypatch.setattr("artmind.extraction_check.sample._graph_extraction", lambda d: True)
    return logs


def _invoke(args):
    out = CliRunner().invoke(cli, ["extraction", *args, "--compact"])
    assert out.exit_code == 0, out.output
    return json.loads(out.output)


def test_drops_reports_the_summary_in_the_envelope(tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    payload = _invoke(["drops", "--domain", "ops"])
    assert list(payload)[:3] == ["command", "warnings", "next"]
    assert payload["command"] == "extraction drops"
    assert payload["reasons"][0]["reason"] == "bad_link" and "samples" not in payload["reasons"][0]
    assert payload["over_threshold"] == ["bad_link"]  # 1 of 2 items
    assert any("bad_link" in w for w in payload["warnings"])


def test_drops_samples(tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    payload = _invoke(["drops", "--domain", "ops", "--samples", "3"])
    assert payload["reasons"][0]["samples"] == [{"folder": "a~1", "item": "C4"}]


def test_check_dry_run_makes_no_call_and_writes_nothing(tmp_path, monkeypatch):
    logs = _vault(tmp_path, monkeypatch)
    monkeypatch.setattr(runner, "default_llm", lambda model: (_ for _ in ()).throw(AssertionError("LLM")))
    monkeypatch.setattr("artmind.cli._extraction_check_model", lambda: "m1")
    payload = _invoke(["check", "--domain", "ops", "--sample", "5", "--dryRun"])
    assert payload["dry_run"] is True
    assert payload["sample"] == {"requested": 5, "eligible": 1, "chunks": 1}
    assert payload["chunks"] == [{"chunk_id": "c1", "doc_id": "d1", "domain": "ops", "facts": 1}]
    assert payload["llm"]["calls"] == 2 and payload["llm"]["model"] == "m1"
    assert not (logs / "extraction-check").exists() and not (logs / "extraction-check-cache").exists()
    assert any("chunk text" in w for w in payload["warnings"])


def test_check_runs_writes_a_private_run_and_prints_no_claims(tmp_path, monkeypatch):
    logs = _vault(tmp_path, monkeypatch)
    calls = []

    def llm(prompt):
        calls.append(prompt)
        if "never saw the passage" in prompt:
            return json.dumps({"claims": ["Dana Ortiz restarted a batch."]})
        return json.dumps({"claims": [{"claim": "Dana Ortiz restarted the batch", "recovered": "yes"}]})

    monkeypatch.setattr(runner, "default_llm", lambda model: llm)
    monkeypatch.setattr("artmind.cli._extraction_check_model", lambda: "m1")
    payload = _invoke(["check", "--domain", "ops", "--sample", "5"])

    assert len(calls) == 2
    assert payload["summary"]["claims"] == 1.0
    assert payload["chunks"][0]["chunk_id"] == "c1" and "written" not in payload["chunks"][0]
    assert "judged" not in payload["chunks"][0]
    assert "Dana Ortiz" not in json.dumps(payload)  # no claim text on stdout
    assert payload["drops"]["reasons"][0]["reason"] == "bad_link"
    run = json.loads(open(payload["run"]).read())
    assert run["chunks"][0]["written"] == ["Dana Ortiz restarted a batch."]
    assert run["domain"] == "ops" and run["seed"] == 0
    assert payload["run"].startswith(str(logs / "extraction-check"))


def test_check_sample_from_and_compare(tmp_path, monkeypatch):
    logs = _vault(tmp_path, monkeypatch)
    earlier = runner.write_run({"summary": {"claims": 0.5, "roles": None, "dates": None},
                                "chunks": [{"text_sha": "not-this-one"}]}, logs / "old")
    monkeypatch.setattr("artmind.cli._extraction_check_model", lambda: "m1")
    payload = _invoke(["check", "--domain", "ops", "--sampleFrom", str(earlier), "--dryRun"])
    assert payload["sample"]["chunks"] == 0
    assert any("no chunk" in w for w in payload["warnings"])


def test_check_rejects_a_bad_sample_size(tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    out = CliRunner().invoke(cli, ["extraction", "check", "--domain", "ops", "--sample", "0"])
    assert out.exit_code == 2


def test_extraction_commands_are_not_write_commands():
    assert "extraction check" not in cc.WRITE_COMMANDS and "extraction drops" not in cc.WRITE_COMMANDS
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --group dev pytest test/test_extraction_cli.py -v`
Expected: FAIL, `Error: No such command 'extraction'` (exit code 2 assertion).

- [ ] **Step 3: Implement the group in `artmind/cli.py`**

Insert after `retrieval_eval_cmd` (before the `# ── artmind docs ──` banner):

```python
# ── artmind extraction ─────────────────────────────────────────────────────────


@cli.group("extraction")
def extraction_group() -> None:
    """Measure what extraction kept (spec 2026-12-10 §6.8, §13).

    `drops` summarises the drop log (what code rejected from the model's answers, per reason);
    `check` is the sampled reconstruction check. Not proxied. Both read staging and logs/ only;
    `check` sends sampled chunk text to the configured provider and keeps its runs private under
    `<vault>/.artmind/logs/extraction-check/`.
    """


@extraction_group.command("drops")
@click.option("--domain", required=True, help="Domain (a family root includes its children)")
@click.option("--samples", type=click.IntRange(0, 50), default=0, show_default=True,
              help="Items to show per reason (names the model wrote; off by default)")
@compact_option
def extraction_drops(domain: str, samples: int, compact: bool) -> None:
    """Drop-log summary: per reason, its count, share of items and documents; reasons above 5 % warned."""
    import paths
    from artmind.extraction_check.drops import summarise_drops

    _echo_json(summarise_drops(domain, kg_dir=paths.KG_DIR, logs_dir=paths.LOGS_DIR, samples=samples), compact)


def _extraction_check_model() -> str:
    from utils.functions import load_env, resolve_llm_model

    return resolve_llm_model(load_env())


#: Per-chunk keys that hold claim text; kept in the run file, never printed.
_CHECK_PRIVATE_KEYS = ("written", "judged")


@extraction_group.command("check")
@click.option("--domain", required=True, help="Domain (a family root includes its children)")
@click.option("--sample", "sample_size", type=click.IntRange(1, 500), default=30, show_default=True,
              help="Chunks to sample")
@click.option("--seed", type=int, default=0, show_default=True, help="Sampling seed (same seed, same chunks)")
@click.option("--sampleFrom", "sample_from", type=click.Path(path_type=Path), default=None,
              help="An earlier run: sample only chunks with the same text (compare two vaults)")
@click.option("--compare", "compare_path", type=click.Path(path_type=Path), default=None,
              help="An earlier run to diff the summary against")
@click.option("--dryRun", "dry_run", is_flag=True, default=False,
              help="Show the sample, call count and cost estimate; make no call, write nothing")
@compact_option
def extraction_check(domain: str, sample_size: int, seed: int, sample_from: Path | None,
                     compare_path: Path | None, dry_run: bool, compact: bool) -> None:
    """Reconstruction check: a model writes each sampled chunk's claims from what was extracted
    from it; a judge reports the share of the chunk's claims, roles and dates recovered."""
    import paths
    from artmind.extraction_check import runner, sample
    from artmind.extraction_check.drops import summarise_drops

    try:
        only = runner.sample_shas(runner.load_run(sample_from)) if sample_from else None
        before = runner.load_run(compare_path) if compare_path else None
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    eligible = sample.eligible_chunks(domain, kg_dir=paths.KG_DIR)
    rows = sample.pick(eligible, sample_size, seed, only_shas=only)
    for r in rows:
        r["neighbourhood"] = sample.neighbourhood(Path(r["folder"]), r["chunk_id"])
    model = _extraction_check_model()
    warnings = ["sends the sampled chunk text to the configured provider"]
    if not rows:
        warnings.append(f"{domain}: no chunk to check" + (" with the same text as --sampleFrom" if only is not None else ""))
    head = {"domain": domain, "seed": seed, "warnings": warnings,
            "sample": {"requested": sample_size, "eligible": len(eligible), "chunks": len(rows)}}
    if dry_run:
        _echo_json({**head, "dry_run": True,
                    "chunks": [{"chunk_id": r["chunk_id"], "doc_id": r["doc_id"], "domain": r["domain"],
                                "facts": len(r["neighbourhood"]["entities"]) + len(r["neighbourhood"]["relationships"])}
                               for r in rows],
                    "llm": runner.plan_check(rows, model=model, cache_dir=runner.cache_dir())}, compact)
        return
    run = runner.run_check(rows, llm=runner.default_llm(model), model=model, cache_dir=runner.cache_dir())
    run.update({"domain": domain, "seed": seed, "sample": head["sample"]})
    path = runner.write_run(run)
    drops = summarise_drops(domain, kg_dir=paths.KG_DIR, logs_dir=paths.LOGS_DIR)
    warnings += [c["chunk_id"] + ": " + c["failed"] for c in run["chunks"] if "failed" in c]
    warnings += drops["warnings"]
    out = {**head, "run": str(path), "model": model, "summary": run["summary"],
           "chunks": [{k: v for k, v in c.items() if k not in _CHECK_PRIVATE_KEYS} for c in run["chunks"]],
           "drops": {k: v for k, v in drops.items() if k != "warnings"}}
    if before is not None:
        out["compare"] = runner.compare_runs(before, run)
    _echo_json(out, compact)
```

And in `COMMAND_GROUPS`, the top-level entry:

```python
        {"name": "Ingestion", "commands": ["ingest", "preprocess", "extraction"]},
```

plus the group's own entry, beside `"artmind retrieval": [...]`:

```python
    "artmind extraction": [
        {"name": "Extraction check", "commands": ["drops", "check"]},
    ],
```

Notes for the implementer:
- A failed chunk's `failed` text is the provider's error message: it carries no corpus text. Keep it.
- Do not put `write_text` or `neo4j_session(` in the callback (the contract scan in
  `test/test_cli_conventions.py::test_a_command_that_writes_is_declared` reads callback source); the file
  writes are in `runner.py`.
- `--dryRun` here is a plain `click.option`, not `dry_run_option`, because the command is not in
  `WRITE_COMMANDS` (design note 6). If `test_cli_conventions.py` grows a rule against a `--dryRun` outside
  `WRITE_COMMANDS`, add `"extraction check"` to its allow-list with the reason "spends LLM calls; writes
  only its own run under logs/".

- [ ] **Step 4: Run the new tests and the CLI contract tests**

Run: `uv run --group dev pytest test/test_extraction_cli.py test/test_cli_conventions.py test/test_cli_conventions_unit.py test/test_cli_guide.py -v`
Expected: PASS. `test_cli_guide.py` fails if `extraction` is not in `COMMAND_GROUPS`.

- [ ] **Step 5: Run the full suite**

Run: `just dev-test` (or `uv run --group dev pytest test/ -q`)
Expected: the P6 baseline plus the new tests, nothing newly failing. The plugin fixtures are not affected
(no existing command's JSON changes; the plugin does not call `extraction`).

- [ ] **Step 6: Commit**

```bash
git add artmind/cli.py test/test_extraction_cli.py
git commit -m "feat(extraction): artmind extraction drops and extraction check"
```

---

### Task 6: Docs, skill, justfile, roadmap

**Files:**
- Modify: `CLAUDE.md` (repo layout table: a new row after the `artmind/retrieval_eval/` row; the command
  routing quick reference: a new bullet after `artmind retrieval <cmd>`)
- Modify: `artmind/skills/artmind-ingestion-helper/SKILL.md` (Situation Map: a new situation)
- Modify: `justfile` (two recipes after `retrieval-eval`)
- Modify: `docs/superpowers/plans/2026-12-11-schema-led-extraction-roadmap.md` (P7 row: built)
- Modify: `docs/kg-extraction-study/00-status.md` (B9 line: built in P7)

- [ ] **Step 1: CLAUDE.md layout row** (after the `artmind/retrieval_eval/` row)

```markdown
| `artmind/extraction_check/` | The extraction check (spec `docs/superpowers/specs/2026-12-10-extraction-redesign-design.md` §6.8, §13; plan `docs/superpowers/plans/2026-12-12-schema-led-extraction-p7-extraction-check.md`). `drops` (`artmind extraction drops --domain D [--samples N]`: per reason from `logs/extraction-debug/<domain>/<folder>/drops.json`, count, share of items = kept observations + relationships + removed items, documents; `downgraded`/`undeclared_type`/`undeclared_property`/`bad_value` are `adjusted`, not removed; a reason above 5 % is in `over_threshold` and warned; open-mode domains log no drops and are warned; item text only with `--samples`). `sample` (staged chunks ≥ 200 chars, tables and chunks-only domains skipped; a chunk's neighbourhood = staged observations/relationships with its `chunk_id`, read from staging, no Neo4j; `render_facts` never shows `context`), `prompts` (writer sees only the facts, judge sees the chunk and the claims; shares of claims (partial = 0.5), roles and dates), `runner` (two calls per chunk, cache `logs/extraction-check-cache/`, runs `logs/extraction-check/<ts>.json`, private). `artmind extraction check --domain D [--sample 30] [--seed] [--sampleFrom RUN] [--compare RUN] [--dryRun]`: `--sampleFrom` keeps chunks whose `text_sha` an earlier run scored, to compare two vaults; stdout has ids, counts and shares, never claims. **Sends sampled chunk text to the configured provider**; not in `WRITE_COMMANDS` (writes only its own logs), not proxied. |
```

- [ ] **Step 2: CLAUDE.md routing bullet** (after the `artmind retrieval <cmd>` bullet)

```markdown
- `artmind extraction <cmd>` — `drops` (drop-log summary, no LLM), `check` (sampled reconstruction check; LLM, `--dryRun` shows calls and cost) (not proxied; runs stay in the vault's `logs/`)
```

- [ ] **Step 3: Skill situation** — in `artmind/skills/artmind-ingestion-helper/SKILL.md`, under `## Situation Map`,
  add a situation in the style of its neighbours (read the section first and match its heading level):

```markdown
### "How much did extraction drop?" / "Is extraction losing facts?"

- `artmind extraction drops --domain <d>` — per reason, its count and share of items. A reason in
  `over_threshold` (above 5 %) needs an explanation: `undeclared_relationship` usually means the schema
  lacks a relationship the text has; `unlinked_endpoint` means an endpoint was not a mention of the
  document. `--samples 5` shows the items (names the model wrote). Only `extraction: linking` domains
  log drops.
- `artmind extraction check --domain <d> --dryRun` first: it shows the sample, the LLM calls (two per
  chunk) and the cost. Then run it without `--dryRun`. It sends sampled chunk text to the configured
  provider. Read `summary.claims`, `summary.roles`, `summary.dates` (shares recovered).
- To compare two vaults over the same notes: run `check` in the first, then in the second with
  `--sampleFrom <first run file> --compare <first run file>`.
- From a Claude Code shell, unset `ANTHROPIC_BASE_URL` for the run (`env -u ANTHROPIC_BASE_URL artmind
  extraction check ...`), as for any real LLM step.
```

- [ ] **Step 4: justfile recipes** (after `retrieval-eval *args:`)

```make
extraction-drops domain *args:
    uv run artmind extraction drops --domain {{domain}} {{args}}

extraction-check domain *args:
    uv run artmind extraction check --domain {{domain}} {{args}}
```

- [ ] **Step 5: Roadmap and status**

In the roadmap's P7 row, append to the last cell: ` **Built** (plan
`2026-12-12-schema-led-extraction-p7-extraction-check.md`): `artmind/extraction_check/`, commands
`extraction drops` and `extraction check`.` In `docs/kg-extraction-study/00-status.md`, append to the B9
line: ` (built P7: `artmind extraction drops`, `artmind extraction check`)`.

- [ ] **Step 6: Run the doc-adjacent tests and commit**

Run: `uv run --group dev pytest test/test_cli_conventions.py test/test_cli_guide.py -q`
Expected: PASS (the contract test scans skills and the justfile for deprecated spellings).

```bash
git add CLAUDE.md artmind/skills/artmind-ingestion-helper/SKILL.md justfile \
  docs/superpowers/plans/2026-12-11-schema-led-extraction-roadmap.md docs/kg-extraction-study/00-status.md
git commit -m "docs(extraction): extraction drops and check in CLAUDE.md, skill, justfile, roadmap"
```

---

### Task 7: Real-vault smoke (pilot vaults, few LLM calls)

The user allowed real LLM calls and the pilot vaults for this work. Pilot vaults only: kgx_bank_d (linking,
roles; Neo4j not needed) and kgx_bank_a (open mode, same four public `cases/` notes). Never a private vault.
Run the branch code with `uv run --project <worktree>` from inside the vault, and unset
`ANTHROPIC_BASE_URL`.

- [ ] **Step 1: Drops on both vaults (no LLM)**

```bash
cd ~/artmind_vaults/kgx_bank_d && env -u ANTHROPIC_BASE_URL ARTMIND_NO_PROXY=1 uv run --project /Users/surjitdas/projects/artmind9/.claude/worktrees/kg-extraction-review artmind extraction drops --domain banking.cases --compact
```

Expected: `mode: linking`, 4 documents, `logged` 3, `undeclared_relationship` the top reason (the pilot
logged 5 in one note). In kgx_bank_a: `mode: open` and the open-mode warning.

- [ ] **Step 2: Dry run, then a real check on kgx_bank_d (≤ 8 calls)**

```bash
cd ~/artmind_vaults/kgx_bank_d && env -u ANTHROPIC_BASE_URL ARTMIND_NO_PROXY=1 uv run --project /Users/surjitdas/projects/artmind9/.claude/worktrees/kg-extraction-review artmind extraction check --domain banking.cases --sample 4 --dryRun --compact
```

Then the same command without `--dryRun`. Expected: `summary.chunks_scored` 4 (or failures named in
`warnings`), shares between 0 and 1, a run file under `.artmind/logs/extraction-check/`.

- [ ] **Step 3: The same chunks on kgx_bank_a, compared**

```bash
cd ~/artmind_vaults/kgx_bank_a && env -u ANTHROPIC_BASE_URL ARTMIND_NO_PROXY=1 uv run --project /Users/surjitdas/projects/artmind9/.claude/worktrees/kg-extraction-review artmind extraction check --domain banking.cases --sample 4 --sampleFrom <kgx_bank_d run file> --compare <kgx_bank_d run file> --compact
```

Expected: the chunks whose text matches (same notes, so up to 4), and a `compare` block. If no chunk
matches, the chunkers differ between the vaults: record it in the roadmap as a P9 to-do (compare by
document instead) rather than changing the matcher here.

- [ ] **Step 4: Record the result** — counts and shares only (these are public test documents, but the
  convention is counts only) in the roadmap's P7 row or a "P7 smoke" note under it; commit and push.

```bash
git add docs/superpowers/plans/2026-12-11-schema-led-extraction-roadmap.md
git commit -m "docs(roadmap): P7 smoke on kgx_bank_d and kgx_bank_a"
git push origin worktree-kg-extraction-review
```

---

## Self-review notes

- **Spec coverage.** §6.8 drop log: summarised by Task 1 (the log itself already exists, P4a/P5). §13
  "Drop log" row (no reason above 5 % without explanation): `over_threshold` + warning. §13 "Extraction
  recall" row and the reconstruction paragraph: Tasks 2-5 (sampled chunks, model that never saw the text,
  judge, shares of claims, roles and dates; on demand; provider warning; results under `logs/`); "today vs
  v2": `--sampleFrom` + `--compare`. "a new `extraction` group that also reports the drop-log summary":
  `check` includes `drops`.
- **Not in P7** (left for P9 verification): running the check on 30 chunks per corpus and the acceptance
  numbers; the stability (nonce) runs; per-reason explanations.
- **Names used across tasks:** `summarise_drops`, `family_domains`, `document_folders`,
  `extraction_mode_of` (Task 1); `eligible_chunks`, `pick`, `neighbourhood`, `render_facts`, `text_sha`,
  `_graph_extraction` (Task 2); `writer_prompt`, `judge_prompt`, `parse_claims`, `parse_judged`,
  `score_chunk`, `summarise`, `PROMPT_VERSION`, `CHUNK_CHARS` (Task 3); `run_check`, `plan_check`,
  `default_llm`, `cache_dir`, `runs_dir`, `write_run`, `load_run`, `sample_shas`, `compare_runs` (Task 4);
  `_extraction_check_model`, `_CHECK_PRIVATE_KEYS` (Task 5).
