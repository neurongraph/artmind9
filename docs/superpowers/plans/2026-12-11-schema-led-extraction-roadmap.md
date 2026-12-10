# Schema-led extraction: implementation roadmap

Spec: `docs/superpowers/specs/2026-12-10-extraction-redesign-design.md` (all choices C1-C11 decided).
Evidence: `docs/kg-extraction-study/` (notes 06-17, register `00-status.md`).
Baseline to return to: tag `baseline/pre-schema-led-extraction` (master `2e41940e`).

The spec spans nine subsystems. Each gets its own plan, written just before it is built, so every plan
reads the code as the previous plans left it. Each plan ends in working, tested software and its own
commit series on its own branch, merged to master only when its plan is done.

## Plans and order

| # | Plan | Spec | Depends on | Ships |
|---|---|---|---|---|
| P1 | **Schema contract** (`2026-12-11-schema-led-extraction-p1-schema-contract.md`, written) | §7.1, §7.2, §7.5, §11.1, §11.2, §11.5 | — | `identity: part`; one identity-tools gate; `types:` with families; `relates_to` entries with roles; `identifier:`; property `unit:` / `values:`; `admit:`; `citations:`; validate checks. Existing schemas stay valid. |
| P2 | Structure tree, structure-aware passages, `query part` | §6.2, §9.3 | P1 | `artmind/structure.py`; `structure.json` in staging; `passages.split` on the tree (`SPLIT_VERSION` 2); `artmind query part` (text by path / number; part identity added in P5). |
| P3 | Domain vocabulary | §6.3, §10 | P1 | `domains/vocabulary/<domain>.yaml` store; `artmind vocabulary propose/list/show/accept/merge/rename/split/reject` (tier 1, `--dryRun`, `effect`); admission rules; promotion and rekey in staging; kin words split (C11); narrator and name corrections read from it. |
| P4 | Linking pipeline | §6.1, §6.3, §6.4, §6.6-§6.8, §7.4, §7.6, §8.1 | P1, P3 | per-chunk candidates; call 1 linking (mentions, occasions with role edges, categories); call 2 relationships; code checks + drop log; `_derivation`; occasion contract; relative dates in code (C6); described people (B7); name-variant folding + narrowed canonicalisation (C3). Behind `extraction: linking` in the schema until P8; deletes `artmind/experiments/`. |
| P5 | Parts | §6.5, §7.3, §8.2, §8.3 | P1, P2, P4 | part candidates from the tree; classification call; part keys (identifier, number + title, version-scoped); members (`HAS_MEMBER`); citations (`AMENDS` / `REFERS_TO`); identifier-property keys for every kind; `query part` gains identity, members, citations. |
| P6 | Readers | §9 | P1, P4 (P5 for parts) | mart by role, family, derivation; `query happenings` by role; insights (transition family, narrator anchor, schema classes); answerability; `entity-context` / patterns show role and derivation; `views validate` warnings; every hard-coded class / predicate in note 15 §9 removed. |
| P7 | Extraction check | §6.8, §13 | P4 | `artmind extraction check` (sampled reconstruction) and drop-log summary in a new `extraction` group. |
| P8 | Schema rework | §11 | P1, P4, P5 | all 17 packaged schemas rewritten; `extraction: linking` made the default and the switch removed; `artmind-create-schema` skill and references; vault-only schema ports documented. |
| P9 | Rollout and verification | §12, §13 | all | data-model bump with v1 read-only gate (C9); v2 vault procedure and carry-over commands; verification runs on banking, journal, contracts, fiction, sales against §13's pass lines (C10). |

P2 and P3 can be built in parallel after P1 (different files). P6's role and family readers can start
after P1 + P4; its part-specific bits wait for P5.

## Cross-plan rules

- Every write command a plan adds goes in `cli_conventions.WRITE_COMMANDS` with a tier-1 `--dryRun`
  and `test/test_dry_run_<command>.py`.
- Every graph write path that changes what the catalogue reads calls `catalogue.state.bump`.
- No class, predicate or word list for one corpus in code; defaults that encode English stay overridable
  per schema.
- Private corpora (journal, contracts) never enter tests or docs; tests use synthetic text and the public
  banking / fiction / sales documents.
- After a plan that changes CLI JSON: regenerate the Obsidian fixtures
  (`ARTMIND_REGEN_PLUGIN_FIXTURES=1`) and run `just obsidian-plugin-test`.
- Each plan's last task updates `CLAUDE.md`'s repo-layout rows it touched.
