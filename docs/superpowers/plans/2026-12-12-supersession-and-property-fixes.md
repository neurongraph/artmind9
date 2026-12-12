# Supersession and property fixes (study bugs F1-F3) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** three artmind bugs found by the banking pilot (`docs/kg-extraction-study/10-banking-pilot.md`,
"Refined re-run"): the conflict adjudicator retires documents on its own judgement (3 of 3 wrong), a
cross-domain supersession cannot be undone from the CLI, and a measure the model returns as an object is
dropped. **Folded into P6** (user, 2026-12-12): built on the schema-led branch as P6 Tasks 9-11; this
file keeps the full task text. Task 4's docs go into P6 Task 12.

**Architecture:** the adjudicator's `superseded` verdict stops applying anything and writes a supersession
proposal (a new curation kind) that a person accepts or rejects; `ingest unsupersede` resolves documents
across domains and by record id; property flattening turns a `{value, unit}` object into one string.

**Tech stack:** Python 3.14, Click, pytest (`uv run --group dev pytest`), Neo4j mocked in tests (assert on
Cypher and params sent). CLI conventions: `artmind/cli_conventions.py` (`WRITE_COMMANDS`, tier-1
`--dryRun` with an `effect` block, `test/test_dry_run_<command>.py`).

---

## Evidence (banking pilot, public corpus)

- The adjudicator retired `policy_aml.md` under `policy_customer_identification_v2.md` (both arms) and
  `product_pricing_guide_2026.md` (banking.products) under `interest_rate_schedule_2026_03.md`
  (banking.reference). Neither pair is one document's newer version: they share a topic. The direction
  fell to `_valid_from` (`supersession_direction.decide`), which says which is later, not that one replaces
  the other. A retired document leaves vector search, so a wrong verdict silently removes evidence.
- `ingest unsupersede --domain D` resolves both names inside D, so the cross-domain record above could not
  be undone from either side; it took `temporal.unapply_supersession` by id. That path calls
  `restore_document(older, None)` when the record spans two domains, which skips the restored document's
  embedding sweep.
- An extraction returned `response_time` as an object (`{"value": 4, "unit": "hours"}`-shaped);
  `observations.flatten_domain_props` drops every nested object with a warning.

## Design notes (decided here, flagged to the user)

1. **A proposal, never an automatic retirement.** Supersession changes what search can see, so only a
   declaration in the documents (`ingest detect-supersession`) or a person (`ingest supersede`, accepting a
   proposal) applies one. The adjudicator's verdict becomes a proposal with its evidence.
2. **Existing adjudicator supersessions are listed, not undone.** `ingest supersession-proposals list
   --applied` shows records with `detected_by: adjudicator` so each vault's owner can review and undo
   wrong ones with the fixed `unsupersede`.
3. **Flatten only measure-shaped objects.** An object whose keys are a value (`value`, `amount`, `number`,
   `quantity`) plus an optional `unit` / `currency` becomes `"<value> <unit>"`; any other object is still
   dropped with the warning. The real fix for a schema is to declare the property (in the schema-led work,
   `unit:`); this keeps the fact meanwhile.

---

### Task 1: Supersession proposals

**Files:** create `artmind/supersession_proposals.py`; modify `artmind/conflicts.py` (the `superseded`
branch ~line 277), `artmind/cli.py` (new `ingest supersession-proposals` group), `artmind/cli_conventions.py`
(`WRITE_COMMANDS` for `accept` / `reject`), `cli.COMMAND_GROUPS` (CLI guide); tests
`test/test_supersession_proposals.py`, `test/test_dry_run_supersession_proposals_accept.py`,
`test/test_dry_run_supersession_proposals_reject.py`, existing `test/test_conflicts*.py`.

- A proposal is a curation record (`curation_records`, new kind `supersession_proposals`, one JSON file per
  proposal, travels with the vault like conflicts): `{id, newer_doc_id, older_doc_id, newer_name,
  older_name, domains, direction_by ("metadata" | "effective_date" | null), aspect, evidence_a,
  evidence_b, model, proposed_at, status: "open" | "accepted" | "rejected", decided_at}`. Id: sha1 of
  `newer|older` (or of the sorted pair when the direction is undecided), so re-detection rewrites nothing
  and a rejected proposal is never reopened (the record wins over a fresh detection, as conflicts do).
- The adjudicator's `superseded` branch resolves the two documents and the direction exactly as now, then
  writes the proposal instead of calling `apply_supersession`; its return value says
  `{"proposed": <id>}`. An undecided direction is still proposed (with both names; the person chooses).
- CLI under `ingest`:
  - `supersession-proposals list [--domain D] [--status open|accepted|rejected|all] [--applied]`
    (read-only): proposals; `--applied` lists supersession records with `detected_by == "adjudicator"`
    (applied before this fix), each with a ready `ingest unsupersede` command in `next`.
  - `supersession-proposals accept ID [--newer NAME] [--dryRun]`: applies through `apply_supersession`
    with `detected_by="adjudicator-reviewed"`; `--newer` is required when the direction is undecided;
    tier-1 dry run with the `effect` of `ingest supersede`.
  - `supersession-proposals reject ID [--dryRun]`: marks it rejected; writes nothing else.
- The conflicts detection summary counts `superseded_proposed` instead of applied supersessions.

- [ ] **Step 1: failing tests**: a `superseded` verdict sends no `SUPERSEDES` write and no retirement
  (assert the recorded Cypher), writes one proposal file; re-detecting the same pair rewrites nothing; a
  rejected proposal stays rejected on re-detection; `accept` applies (params of `apply_supersession`),
  `accept` of an undecided proposal without `--newer` fails with exit 1; `reject`; `list --applied` reads
  supersession records by `detected_by`; dry runs write nothing.
- [ ] **Steps 2-4:** implement; run `test/test_supersession_proposals.py test/test_dry_run_supersession_*.py
  test/test_conflicts*.py test/test_cli_conventions.py test/test_cli_guide.py`.
- [ ] **Step 5: commit** `fix(conflicts): a superseded verdict is a proposal, never a retirement`.

### Task 2: `ingest unsupersede` across domains and by id

**Files:** `artmind/cli.py` (`ingest_unsupersede`), `artmind/temporal.py` (`unapply_supersession`'s restore
call); tests `test/test_unsupersede_cross_domain.py`, existing `test/test_dry_run_unsupersede.py` (or the
file that covers it).

- `--domain` becomes repeatable and comma-splittable (the CLI convention); both names are resolved across
  the given domains (`d._domain IN $domains`); an ambiguous name lists its domains.
- New `--id RECORD_ID` (mutually exclusive with `--newer/--older`): reads the supersession record file and
  undoes it by its document ids, whatever their domains.
- `unapply_supersession` restores the older document with **its own** `_domain` (read from the graph),
  never `None`, so the embedding sweep runs.
- `--domain` keeps working with one value (no alias needed: the option name does not change).

- [ ] **Step 1: failing tests**: two documents in `banking.products` and `banking.reference` resolve with
  `--domain banking.products,banking.reference`; `--id` resolves from a record file; the restore call
  receives the older document's domain (assert the argument); dry runs send no write.
- [ ] **Steps 2-5:** run `test/test_unsupersede*.py test/test_dry_run_unsupersede*.py test/test_lifecycle*.py
  test/test_cli_conventions.py`; commit `fix(ingest): unsupersede across domains and by record id`.

### Task 3: Measure-shaped objects flatten to one value

**Files:** `artmind/observations.py` (`flatten_domain_props`), the matching edge path in `artmind/ingest.py`
(`_flatten_props`, ~line 3249); test `test/test_flatten_measures.py`.

- `{"value": 4, "unit": "hours"}` → `"4 hours"`; `{"amount": 100000, "currency": "GBP"}` → `"100000 GBP"`;
  `{"value": "<0.5%"}` → `"<0.5%"`; a value key holding a list or object, or any extra key besides the value
  and unit keys, → dropped with today's warning. Log the flattening at debug.

- [ ] **Steps 1-5:** tests first; run `test/test_flatten_measures.py test/test_observations*.py
  test/test_ingest*.py -q`, then the full suite once; commit `fix(observations): keep measure-shaped objects
  as one value`.

### Task 4: Docs

CLAUDE.md: the conflicts / supersession rows (proposals; `unsupersede` across domains and by id), the
curation kinds list; `artmind/skills/artmind-curate/SKILL.md` (review supersession proposals; review
`--applied` ones once); `artmind/skills/artmind-ingestion-helper/` where `unsupersede` is described. Mark F1-F3
done in `docs/kg-extraction-study/00-status.md` (on the schema-led branch, or note it in the PR). Full suite
once; commit `docs(curation): supersession proposals and cross-domain unsupersede`.

---

## Self-review notes

- F2 → Task 1 (proposal, list of earlier applied ones); F1 → Task 2 (domains, id, restore domain);
  F3 → Task 3.
- Names: `supersession_proposals` (module, curation kind, CLI group), `direction_by`, `status`,
  `adjudicator-reviewed`, `superseded_proposed`, `--applied`, `--id`.
- Risks: the Curate tab's conflicts pane and the Obsidian plugin may show adjudicator supersessions as
  applied; they read the graph, so they simply see fewer. A Curate pane for proposals is left to the
  schema-led P9 Curate work (roadmap), noted in the PR.
