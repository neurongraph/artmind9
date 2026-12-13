# Schema-led extraction P8c: open mode removed — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** linking is the only extraction pipeline. A schema that fails the contract fails `domains validate`
and ingest refuses it with a message that points at the port guide. The open pipeline's code, prompts, CLI
commands and the 16 legacy fallbacks are deleted.

**Architecture:** removal only, plus two checks: `contract_issues` feeds `validate_schema` (so
`domains validate`, `validate_all`, the harmonizer and `test_shipped_schemas_validate` all gate on it), and
`extract_kg` refuses a failing schema where it now runs the `MetaIncomplete` preflight. No data-model bump
(that is P9). v1 vaults keep answering queries. Readers lose the pre-contract fallbacks, so on a v1 graph
they answer with less detail (user, 2026-12-13).

**Tech stack:** Python 3.14, Click, pytest. No Neo4j and no LLM in tests. One real smoke at the end on the
pilot vaults.

**Decisions:** roadmap `2026-12-11-schema-led-extraction-roadmap.md`, "P8 schema rework: decisions" item 4
(P8c scope), and these, taken 2026-12-13:

1. **Ingest refuses, port first.** 12 of 15 local vaults have at least one failing schema. They keep
   querying; ingest of a failing domain refuses (file failed, `kg_error` names the first issues and
   `docs/schema-port-guide.md`). They are re-extracted as v2 vaults in P9.
2. **The benchmark comparison stays in P9** (spec §13 against the `baseline/pre-schema-led-extraction`
   install). P8c does not run benchmarks.
3. **`extraction:` key:** `extraction: open` is a validation error ("open mode was removed in P8c; port the
   schema"). `extraction: linking` is accepted and ignored, with a WARN to remove the key (the pilot vaults
   carry it). Any other value stays an error. The `mode` contract code goes; the code list loses it.
4. **`named_classes` stays** (preprocess `names_step` uses it); it moves out of `canonicalize.py`, which
   is deleted.
5. **The properties prompt stays** (linking, backfill, retime share it) with `load_meta`, `_fill`,
   `relationship_pairs` and whatever `assemble_properties_prompt` reads from `meta.yaml`.
6. **JSON keys are never removed.** `domains validate` keeps `contract_warnings` and `contract_count`; the
   same issues now also appear in `violations` and make `ok` false. `query`/`job-status` keys unchanged.

## Which tests to run

The full suite runs after Tasks 1, 3 and 4, and at the end. Between steps run the touched test files plus
`/tmp/p8b_schema_tests.txt` (regenerate with the `git grep` in the P8b plan).

## Task 1: ingest runs linking only

**Files:** `artmind/ingest.py` (`extract_kg` ~4830-5630, `_name_candidates` ~3451, `_merge_entity_pieces`
~3161, `_merge_relationship_pieces` ~3185, `_ChunksOnly` ~4432, imports :48-61), `artmind/extraction_check/drops.py`
(`extraction_mode_of`), `artmind/vocabulary/promote.py:45`, `test/conftest.py:113-118` (open seeds), the open-mode
test files listed below.

- [ ] Delete the `linking` flag: every `if linking:` branch becomes unconditional (chunks-only excepted);
  the open branches go (vocabulary retrieval, entities/relationships prompts and their merges,
  `canonicalize_document`, `_name_candidates`, the `drops.json` unlink).
- [ ] `extraction_check.drops`: no mode warning; `mode` in its JSON is always `linking` (key kept).
  `vocabulary/promote.py`: the linking test is always true (delete the helper and its callers' branch).
- [ ] conftest: drop the `extraction: open` prepends.
- [ ] Convert the open-mode ingest tests to the linking seams (the stubs in `test/test_linking_extract_kg.py`
  show the call names): `test_document_context_wiring`, `test_document_dates`, `test_document_entity`,
  `test_extraction_loss_guard`, `test_extraction_truncation`, `test_ingest_concurrency`,
  `test_ingest_extract_kg_retry`, `test_ingest_vault_native`, `test_vault_chunk_cache_merge`,
  `test_parts_extract_kg`, `test_schema_bound_properties`, `test_vocabulary_cli_rekey`,
  `test_vocabulary_upkeep`. Keep what each test asserts (dates, loss guard, retry, concurrency, cache
  merge) — change only how the LLM is stubbed. `test_linking_extract_kg.py::test_open_schema_is_unchanged`
  and `test_linking_mode.py` open tests are deleted.
- [ ] Commit `refactor(ingest): linking is the only extraction pipeline`.

## Task 2: the contract is an error; ingest refuses

**Files:** `artmind/schema_validate.py` (`validate_schema` :310, `extraction_mode` :590, `contract_issues`
:909, `CONTRACT_CODES`, `schema_warnings` :1001), `artmind/cli.py` `domains validate` (:763-905),
`artmind/ingest.py` preflight (~4840), tests.

- [ ] Tests first: `validate_schema` returns a schema's contract issues (by code text); `extraction: open`
  is an error naming the port guide; `extraction: linking` is a WARN to remove the key; `domains validate`
  `ok` false with issues in `violations` and still in `contract_warnings`/`contract_count`; `extract_kg`
  on a failing schema makes no LLM call, returns None, `kg_error` names the issue count, the first issue
  and `docs/schema-port-guide.md`; a chunks-only schema is never refused.
- [ ] Implement. `extraction_mode` is deleted (callers gone in Task 1). `contract_issues` loses the
  `mode` code and the part-in-open-schema check. `schema_warnings` no longer adds contract items (they are
  errors now), so nothing is reported twice. The `MetaIncomplete` preflight is replaced by the contract
  check (the properties prompt's own `MetaIncomplete`, if any, stays where the properties prompt is built).
- [ ] Fix the 28 tests the probe found (scaffold/run-folder fixtures with pre-contract stub schemas,
  `test_schema_validate*`, `test_schema_contract`, `test_temporal_flags`, `test_object_types`,
  `test_class_identity`, `test_harmonizer`, `test_domains_cli`, `test_preprocess_binding`,
  `test_vault_scaffold`): give their stub schemas `identity:` (and roles/types where they declare
  occasions), never weaken the assertion.
- [ ] Full suite. Commit `feat(schemas): the schema-led contract is an error; ingest refuses a failing schema`.

## Task 3: dead code removed

**Files:** `artmind/canonicalize.py` (delete; `named_classes` + its constants move to
`artmind/identity_classes.py` or `schema_validate.py`, callers `preprocess/names_step.py`,
`test_identity_gates.py`), `artmind/prompt_builder.py` (`assemble_entities_prompt`,
`_render_vocabulary_section`, `_class_enum`, `_render_class_block` if only open uses it,
`assemble_relationships_prompt`), `artmind/extraction.py` (`build_entities_prompt`,
`build_relationships_prompt`), `artmind/domains/meta.yaml` (`entities`, `relationships`,
`canonicalization` templates; `kind_naming_rules` / `identity_naming_rules` only if the properties prompt
does not read them), `artmind/cli.py` (`domains entities-prompt`, `relationships-prompt`), `justfile`
:247-257, `artmind/schema_reference.py` (assembled prompts: properties only; `entities` and
`relationships` keys dropped from the fragment, not from any JSON), `artmind/env.example`
(`ARTMIND_NAME_LOOKUP*`), conftest `_name_lookup` fixture, `scripts/phase3_vertical_slice.py` (delete or
drop its canonicalize use), tests (`test_canonicalize.py` but the `named_classes` tests, `test_name_lookup.py`,
`test_extraction_meta.py`, the open parts of `test_prompt_builder.py`, `test_extraction.py`,
`test_schema_naming_guidance.py`, `test_journal_schema_guidance.py`, `test_schema_reference.py`,
`test_update.py:68` guard).

- [ ] `git grep` each deleted name afterwards: zero hits in `artmind/`, `test/`, `justfile`, skills.
- [ ] Full suite. Commit `refactor: remove the open extraction pipeline's code and commands`.

## Task 4: legacy fallbacks deleted

**Files:** the 16 `legacy: removed in P8` sites (`graph_query.py:2602-2603,2742-2745`,
`insights/detectors/communities.py:30`, `same_as.py:214`, `transitions.py:135`, `narrate.py:111`,
`insights/profile.py:267`, `mart/declaration.py:17,29,123,137`, `mart/links.py:117`).

- [ ] Each reader reads the schema's roles, families and narrator only. A schema with no role class gives
  the reader nothing for that slot (no class-name guess); the mart refuses a dimension it cannot resolve
  with the same message style as "several role classes".
- [ ] Tests that relied on a fallback get a role-declaring schema, or assert the new empty answer. Assert
  on the Cypher and params sent for `happenings`.
- [ ] `git grep -n 'legacy: removed in P8'` is empty. Bump `DETECTORS_VERSION` if a detector's output
  can change. Full suite. Commit `refactor(readers): the pre-contract fallbacks are removed`.

## Task 5: P8b review follow-ups

- [ ] Insights: a v1 `relationship_to_diarist` value and a v2 `relationship_to_anchor` value are compared
  as one kin word (`spouse` = `spouse_of`, via the kinship aliases), so a mixed vault's duplicates agree.
  Test first.
- [ ] Schemas (changelog rows in `docs/schema-changelogs/p8b/`): project_governance guidance says which
  class a reached milestone is (MILESTONE status, not a PROJECT_EVENT type, unless the document records the
  day it was reached); technical_paper drops `evidence_type` (the type families say it); sales_collateral
  folds `proof_of_concept` into `pilot`. Contract test stays at 0.
- [ ] Commit `fix: P8b review follow-ups`.

## Task 6: docs and skills

- [ ] CLAUDE.md: the `canonicalize.py` row is rewritten (what is left: `named_classes`; vocabulary and
  linking live in `artmind/vocabulary/`, `artmind/linking/`), the `--reextract` row, the schemas row ("ingest
  refuses a schema that fails the contract"), `ARTMIND_NAME_LOOKUP` gone.
- [ ] `docs/schema-port-guide.md` (refused, not "still ingests"; no `extraction: open`),
  `artmind-create-schema` SKILL.md (`extraction:` text), `artmind-curate/references/tables.md` (read class
  descriptions with `artmind query orient --domain <d>`), `artmind-ingestion-helper` SKILL.md,
  `artmind-review/references/stage-walk.md`, `docs/projection-pipeline.md`, `docs/CAPABILITIES.md`,
  `docs/vault.md`, `README.md`.
- [ ] Roadmap P8 row: "**P8c built**" with what was removed and the smoke result.
- [ ] Commit `docs: P8c, open mode removed`.

## Task 7: gate, smoke, push

- [ ] Full suite, then `just dev-test-cypher ~/artmind_vaults/kgx_bank_d` (0 rejected). Plugin fixtures if
  CLI JSON changed.
- [ ] Smoke (real LLM, `env -u ANTHROPIC_BASE_URL`, branch code via `uv run --project`): one public note
  re-extracted on kgx_bank_d (linking, ok); one ingest on kgx_bank_a (pre-contract schemas) refused with the
  port message, nothing staged; `query orient`, `happenings`, `insights refresh --noNarrate` and `mart status`
  on kgx_bank_a still answer (counts only).
- [ ] Push `worktree-kg-extraction-review`. Do not merge.
