# index_lite — implementation plan

Date: 2026-12-12. Spec: `docs/superpowers/specs/2026-12-12-index-lite-design.md`.
Branch `dev/index-lite` (worktree `.claude/worktrees/index-lite`). Status: **draft plan;
§0 amendments A1–A9 accepted 2026-12-12**. Builds after (or alongside) `2026-12-12-federated-vault-query.md` — no
code dependency, only the search surfaces.

Test command: `uv run --group dev pytest test/ -q -p no:cacheprovider` (full suite), or the
named files while iterating. Tests use invented folder trees under `tmp_path`, a stubbed
description LLM (the autouse `_no_live_llm` fixture refuses real calls) and a stubbed docling
subprocess. No test reads a real documents folder or a real vault.

---

## 0. Spec amendments I propose (need your yes before the tasks that depend on them)

Found while reading the code. The plan below assumes **A1–A7 are accepted**; each says what
changes if you reject it.

**A1. Harvest candidates reuse `note_output`'s key and suffix verbatim.** The spec says a
harvest candidate is "`_Inbox/<stem> (regenerated).md` with `_regenerated_for` … the
`note_output` pattern, reused". `ingest._note_output_guard`
(`artmind/ingest.py:1033-1053`) already refuses to ingest any file whose frontmatter carries
`_regenerated_for`, and `note_output.clear_stale_pointer` already self-heals the target's
pointer when the candidate is deleted. Proposal: harvest writes the **same**
`REGENERATED_FOR_KEY` and `CANDIDATE_SUFFIX` from `artmind/preprocess/note_output.py`, so
both behaviours apply with zero new ingest code. If rejected: a new key plus a new guard in
`ingest.py` (and a new `NEVER_INGESTED`-adjacent rule) — more surface for the same behaviour.

**A2. Description conversion is a thin docling call, not the ingest pipeline.**
`_convert_binary_via_docling` writes staging, `conversion.json`, page checks — all wrong for
a temp, discarded conversion. Proposal: `index_lite/convert.py` reuses
`docling_render._docling_command` (the subprocess invocation) plus the body render, into
`logs/index-lite-tmp/<run-id>/`, and nothing else. If rejected: importing the ingest
converter drags page_check and staging writes into an indexing command.

**A3. The `[ingest]` extra gates `run`.** docling lives in the optional extra
(`docs/INSTALL.md`); a core-only install must still run `index-lite status` and `readme`
roots (no docling needed). Proposal: `run` calls the existing `_require_ingest_extra()`
helper only when a configured `files`/`project` root has convertible files to read — the
same friendly `ClickException` the chunking commands raise. `readme` mode never needs it.

**A4. Frontmatter parsing reuses the note reader.** Harvest and the README guard read
frontmatter; `note_output` and `ingest` already have a yaml-frontmatter reader (T6/T7 pin the
exact function). Proposal: import it, do not write a second one.

**A5. Three new `EFFECT_KINDS`.** `index_write` (index.md files written), `readme_regenerate`
(marker blocks written or created), `harvest_note` (notes routed). The vocabulary is closed
and tested (`cli_conventions.EFFECT_KINDS`).

**A6. Command shape: a top-level `index-lite` group with `run` and `status`.** Placed under
"Ingestion" in `COMMAND_GROUPS` beside `ingest`/`preprocess` (`cli.py:372-396`);
`"index-lite run": 1` in `WRITE_COMMANDS`. `status` is read-only. (The spec names
`index-lite run|status`; this fixes the routing and tier.)

**A7. LLM cost estimate reuses the backfill helper.** The dry run's `effect.llm` needs
`calls/model/est_cost_usd`; `ingest backfill-properties` already estimates exactly this shape
from a plan (T8 pins the helper's name in `ingest_plan.py`/`backfill.py`). If rejected: a
local estimate table duplicated from it.

**A8. `status` refuses a root another vault's `index_lite.yaml` also names** (decision
2026-12-12, spec §3), naming the other vault. The cross-vault check reads the machine vault
registry (registry spec §9) — outside any vault the registry is `~/.artmind/vaults.yaml` —
and only *registered* vaults are compared; an unregistered folder on disk is out of scope.
If rejected: a warning instead of a refusal, and the split-brain harvest records are
documented as the user's problem.

**A9. The Obsidian plugin gains one "Index folders" command** (decision 2026-12-12, spec
§10): runs `artmind index-lite run --compact` for every configured root, exactly like its
other commands — the plugin parses no config and learns nothing about roots (they live in
`index_lite.yaml`, which the CLI reads). Amends the plugin spec 2026-09-30; its fixture
regeneration (`ARTMIND_REGEN_PLUGIN_FIXTURES=1`) covers the new output. A per-root picker is
a follow-up if one command ever feels too blunt.

**Smaller points (I'll do these unless you say otherwise):**

- `config_path()` is a call-time seam (`ARTMIND_HOME / "index_lite.yaml"`) like
  `kg_views/store.recipes_dir()` — conftest's `ARTMIND_HOME` redirect then reaches it.
- Sidecar and index writes are atomic (temp + `os.replace`, the `table_metadata` pattern);
  the sidecar is written *after* index.md, so a crash leaves a stale sidecar (re-run
  re-reads) rather than a stale index (silently wrong).
- `INDEX_DESC_PROMPT_VERSION = 1` and `README_PROMPT_VERSION = 1` are separate constants:
  a description-prompt change must not regenerate project READMEs.
- The seeded schema is `index_schema.yaml` → domain `index`, `graph_extraction: false`,
  seeded only when absent like every packaged schema.
- Text suffixes read directly (no docling): `.md .txt .csv .json .py .ts .js .yaml .yml .toml
  .html .tex` and friends — the exact list is a constant in `walk.py`, tuned with the
  ignore-list defaults (spec open point 1).

---

## Task order and dependencies

```
T1 config ─► T2 walk + sidecar ─► T3 describe (files mode) ─► T4 render + run (files/readme)
                                    T5 readme reader ─────────┘
                                    T6 project README gen ──► T7 harvest ─► T8 CLI + schema
T9 docs, CLAUDE.md, full suite
```

---

### T1. `artmind/index_lite/config.py` — roots and validation

**Files:** new `artmind/index_lite/` (`__init__.py`, `config.py`); new
`test/test_index_lite_config.py`.

- `RootConfig` frozen dataclass: `name`, `path`, `mode`, `depth` (default 3), `llm`
  (default True), `images` (default False — spec §3/§5, decision 2026-12-13), `ignore:
  tuple[str, ...]`, `max_files` (default 100).
- `config_path()` call-time seam; `load_roots()` — missing file → `[]`; yaml errors →
  `ConfigError(ValueError)` naming the line.
- `validate(root, *, all_names)` raises `ConfigError` naming the root: name
  `[a-z0-9][a-z0-9-]*` and unique; `mode` in `{files, readme, project}`; path not inside a
  vault (`vault.find_vault` on the resolved path — a root inside a vault is a mapping, not
  an index); unknown keys refused; `ignore` globs are strings; `images: on` with `llm: off`
  refused as contradictory.
- `path_exists(root)` — a missing path is a **warning + skip at run** (honest absence, spec
  §3) but an **error at `status`** (the validator).

**Failing tests first:** missing file → `[]`; every refusal names the root; a root inside a
tmp vault refused; `images: on` + `llm: off` refused; `~` expands; defaults applied
(`images` off); round trip of `load_roots` on a written
file.

---

### T2. `walk.py` + `sidecar.py` — the snapshot and the change check

**Files:** new `artmind/index_lite/walk.py`, `sidecar.py`; new `test/test_index_lite_sidecar.py`.

- `walk.py`: `DEFAULT_IGNORES` per mode (spec §5–§7 lists; `.git node_modules .venv
  __pycache__ .DS_Store ~$* .tmp* .#* .icloud` plus per-root `ignore`); `walk_files(root)
  -> list[FileStat(rel, mtime, size)]` — `os.scandir` recursion, sorted, ignores applied on
  names; a directory holding `.artmind/vault.yaml` is skipped with its whole subtree and
  counted for `warnings` (spec §3, 2026-12-13); `find_readme_folders(root, depth)` (T5);
  `sha256_file(path)`.
- `sidecar.py`: the yaml shape of spec §4 (`files`, `readmes`, `harvest`); `load(path)`
  (missing → empty sidecar); `classify(walked, sidecar) -> Classify` with
  `unchanged` (mtime+size equal), `touched` (differ, sha equal — update mtime only),
  `changed` (sha differs), `new`, `gone` (in sidecar, not on disk); `save(path, sidecar)`
  atomic. `gone` files drop their row from the index and their description cache entry stays
  (never pruned, like every cache).

**Failing tests first:** unchanged → nothing to read (assert `sha256_file` not called);
touched → sha read, description kept, mtime updated; changed/new/gone classifications; a
file never read has no `sha256`; ignores applied; a nested vault is skipped and counted;
atomic save leaves no temp on failure.

---

### T3. `describe.py` — temp conversion, bounded sample, cached LLM descriptions

**Files:** new `artmind/index_lite/convert.py`, `describe.py`; new
`test/test_index_lite_describe.py`.

- `convert.py` (A2): `convert_for_description(path, tmp_dir, *, images: bool) -> str | None`
  — text suffixes read directly (bounded by the sample cap); `DOCLING_SUFFIXES` (pdf, pptx,
  docx via `docling_render._docling_command`; html via `html_convert.convert_html`, which
  never touches images) into `tmp_dir`, body rendered, **no page
  check, no page repair, no staging writes**, and image description only when the root says
  `images: on` (spec §5, decision 2026-12-13); `STRUCTURED_EXTENSIONS` (csv, xlsx, xlsm) as
  sheet names + header row + first rows via openpyxl / csv, within the sample cap; image
  files described only with `images: on`; anything else → None. The tmp dir
  lives under `paths.LOGS_DIR / "index-lite-tmp" / <run-id>` and is removed in `finally`
  (spec R3), including on failure — tested by making the LLM stub raise.
- `describe.py`: `SAMPLE_CHARS = 4000` (`ARTMIND_INDEX_SAMPLE_CHARS`); `_describe_llm(model,
  prompt)` — the single seam tests stub (calls `extraction.call_llm`; exceptions → None → a
  name-only row with a warning, never a failed run); prompt = sample + filename + "one line,
  ≤ 200 characters, what this file is"; `INDEX_DESC_PROMPT_VERSION = 1`; cache
  `LOGS_DIR / "index-lite-cache" / f"{sha}.json"` keyed (content sha, prompt version, model),
  read before the call, written after (atomic); `describe(model, file, sample) -> str |
  None`.
- `llm: off` roots never reach `_describe_llm`.

**Failing tests first:** second run with unchanged content = zero LLM calls (cache hit);
changed content = one call; prompt-version or model bump misses the cache; provider failure →
name-only row + warning, run continues; conversion output deleted after the run (assert the
tmp dir is gone, also on the failure path); audio → name-only; images → name-only and **no
image-model call** with `images` off, one cached call each with `images: on`; xlsx → headers
and first rows only; an html file is described from its converted text, with no image call
even under `images: on`; a directory holding `.artmind/vault.yaml` is skipped (T2's walk); text
file sampled
at the cap; `--maxFiles` deferral leaves the remainder for the next run and says so in
`next`.

**Verify:** the two new test files; plus `test/test_docling_render*.py` still green (no
changes to `docling_render.py` itself).

---

### T4. `render.py` + the `run` core for `files` and `readme`

**Files:** new `artmind/index_lite/render.py`, `run.py`; new `test/test_index_lite_render.py`.

- `render.py`: `render_index(root, rows) -> str` per mode (spec §8): frontmatter (title, root
  path, mode, `generated_at`); `files` — `## <subfolder>` sections, `| File | Modified | What
  it is |` tables, mtime `YYYY-MM-DD`, name-only rows say so; `readme` — one row per project
  folder (path, README date, 600-char excerpt); `project` — one `##` section per folder with
  its Summary and the README's disk path.
- `run.py`: `run_root(root, *, dry_run, rebuild) -> Effect`-shaped result — classify (T2),
  cap at `max_files` changed files, describe (T3, skipped on dry run — the plan counts
  instead), render, write `Index/<slug>/index.md` atomic, save the sidecar after. Dry run:
  **stat walk only** — no `sha256_file`, no conversion, no LLM (spec R7); `effect.llm`
  estimated as changed-and-convertible × 1 call via A7's helper; `changes` = `index_write`
  (+ `readme_regenerate` in T6, `harvest_note` in T7).
- `readme` mode reader (was T5, folded here): `find_readme_folders` (T2) + `excerpt(text)` —
  first prose block ≥ 80 chars after the frontmatter and the first heading, bounded 600;
  README mtime+sha through the same sidecar `classify`; folders without a README get
  name-only rows.

**Failing tests first:** rendered markdown for a synthetic tree per mode (golden strings,
invented names); mtime rendered as date; sidecar saved after index.md (assert ordering via a
patched `os.replace` recorder); dry run: no file written, no LLM, no sha, `effect` present
with `dry_run: true`; `--rebuild` re-describes (cache still hits); `llm: off` root renders
name-only rows with zero calls.

---

### T5. `readme.py` — project-mode README generation and the marker guard

**Files:** new `artmind/index_lite/readme.py`; new `test/test_index_lite_readme.py`.

- Constants: `MARKER_BEGIN = "<!-- artmind:index-lite begin -->"`, `MARKER_END = "… end -->"`.
- `parse_sections(text) -> (pre, block, post)` — the marker block if present, else None; the
  frontmatter (A4's reader) stays in `pre`.
- `_readme_llm(model, prompt)` — the seam; prompt = current block + bounded samples of the
  folder's changed files + "regenerate the block; first section `## Summary`; ≤ 100 lines";
  `README_PROMPT_VERSION = 1`; cache keyed (folder samples sha, current block sha, prompt
  version, model) under the same `index-lite-cache` dir.
- `write_readme(path, new_block, recorded_sha) -> action` — the four cases of spec §7:
  `created` (frontmatter `_index_lite: {root, block_sha256}` + block), `inserted` (block
  after frontmatter, nothing else touched), `regenerated` (recorded sha matches), `candidate`
  (sha differs → `README (regenerated).md` beside it + `_regenerated` pointer in the
  original's frontmatter + warning).
- Index desc for the folder = the new block's `## Summary` text (no second call).
- A folder with no mtime changes → no call, no write (spec R "no changes → no regen").

**Failing tests first:** each of the four actions on synthetic READMEs; a user edit inside
the marker block → candidate, original byte-identical apart from the pointer; a user edit
**outside** the block → preserved through a regeneration; `## Deliverable` section written
by hand survives every path (spec R4, and the baseline spec's §4); no mtime change → the LLM
seam is not called; cache hit on re-run.

---

### T6. `harvest.py` — baseline notes into the vault (A1)

**Files:** new `artmind/index_lite/harvest.py`; new `test/test_index_lite_harvest.py`.

- `find_stamped_notes(root) -> list[StampedNote(path, target, project)]` — walk `*.md`, parse
  frontmatter (A4), keep files with `_baseline_for` (a string) and `_baseline_project`;
  unknown `_baseline_*` keys → warning, not failure.
- `route(note, vault_root, sidecar) -> action` (spec §9, deterministic, no LLM):
  - target `<vault_root>/<_baseline_for>` missing → copy to `<vault_root>/_Inbox/<stem>.md`
    (the drafting area; the copy keeps its stamps);
  - target's body sha == the `harvest` record's source sha → update in place;
  - target edited since → `_Inbox/<stem> (regenerated).md` with `note_output`'s
    `REGENERATED_FOR_KEY` and `CANDIDATE_SUFFIX` (A1) + pointer on the target;
  - source sha unchanged since the last harvest → skip.
- Sidecar `harvest` records `{source, sha256, target, harvested_at}`; `run_root` calls this
  after the index write unless `--noHarvest`.
- `_baseline_for` escaping the vault (`..`, absolute) → refused with a warning naming the
  note.

**Failing tests first:** new note → `_Inbox` (and `collect_ingest_files` skips it until
moved — one integration assertion against the real walker); unedited target → in-place
update with stamps preserved; edited target → candidate, and **the existing ingest guard
refuses the candidate** (assert via `ingest._note_output_guard` or a `collect_ingest_files`
run); unchanged source → skip; path escape refused; dry run lists every planned copy as
`harvest_note` changes and copies nothing.

---

### T7. CLI: `index-lite run | status`, conventions, seeded schema

**Files:** `artmind/cli.py` (group + `COMMAND_GROUPS` "Ingestion"), `artmind/cli_conventions.py`
(`"index-lite run": 1`; `EFFECT_KINDS` += `index_write`, `readme_regenerate`, `harvest_note`),
new `artmind/domains/schemas/index_schema.yaml`; new `test/test_cli_index_lite.py`, new
`test/test_dry_run_index_lite_run.py`.

- `run [--root NAME]... [--dryRun] [--rebuild] [--noHarvest] [--maxFiles N] [--compact]` —
  per-root T4/T5/T6 results aggregated; `skipped: [{root, reason}]` for missing paths; one
  `next` when files were deferred ("re-run to continue; N files remain in <root>"). Errors
  (`ConfigError`, `_require_ingest_extra`'s `ClickException` per A3) exit 1.
- `status [--root NAME] [--compact]` — config + last `generated_at` per root, changed-file
  counts from a stat walk, pending harvest counts; validates config (errors exit 1).
- `index_schema.yaml`: `graph_extraction: false`, a short extraction-free prompt block
  (chunking only), `document_entity` absent. Seeded by the existing scaffold path (new file
  in `artmind/domains/schemas/` flows through `setup`/`init` unchanged — verify with
  `test/test_setup*.py`).
- Plugin fixtures: no `index-lite` fixture exists; confirm with
  `ARTMIND_REGEN_PLUGIN_FIXTURES=1 uv run --group dev pytest test/test_plugin_fixtures.py`
  and expect an empty `git diff obsidian/`.

**Failing tests first:** the contract tests (`test_cli_conventions.py`, `test_cli_guide.py`)
red until routed; `run` JSON shape (envelope, `effect`, per-root counts); dry run asserts —
via `test/_dry_run.py` — no LLM call, no conversion, no file write anywhere (index, sidecar,
README, `_Inbox`); `--noHarvest` skips T6; status validates and reports; unknown `--root`
exits 1.

---

### T8. Docs, skill, CLAUDE.md, full suite, live check

**Files:** `CLAUDE.md` (one table row for `artmind/index_lite/` — privacy line: content
samples go to the configured provider; caches and tmp conversions are private; the routing
quick reference gains `artmind index-lite run|status`); `artmind/skills/artmind-ingestion-helper/`
(a short "working-file indexes" section: when a root deserves a vault vs an index);
`docs/superpowers/specs/2026-12-12-index-lite-design.md` status → "implemented" after your
approval of A1–A7.

**Live check (this machine, not in the suite):** a `files` root with a handful of real pdfs
(statements), a `readme` root with two real repos, a `project` root with a slides folder —
run twice; assert the second run makes zero LLM calls and zero conversions (read the cache
dir and the tmp dir); map `Index/**` in a scratch vault and run `ingest sync`; query it with
`vector-text` through the vault's own serve.

`uv run --group dev pytest test/ -q -p no:cacheprovider`, reported verbatim. No commit until
you ask.

---

## Open (2026-12-13)

- [x] Live check on real roots (2026-12-13): `files` (two personal folders), `readme`
  (`~/projects`), `project` (a copy of a work folder). Second run: zero LLM calls, zero
  conversions, tmp folder gone. It drove three fixes (pdf text layer, no answer cap, retry of
  a failed description) and the readme-mode excerpt rework.
- [ ] **Live check: search an index.** Map `Index/**` to a chunks-only domain (the seeded
  `index` schema) in a real vault, `ingest sync "Index"`, and ask `vector-text` / the chat UI
  "where is the warranty for X?" through that vault's own serve.

---

## Risks

1. **The dry run's "no content reads" promise** is the tier-1 contract: T2/T4 tests assert
   `sha256_file` and the conversion seam are untouched on a dry run. If a later change needs
   content on the plan path, the tier drops to 2 — do not weaken the tests instead.
2. **Marker-block parsing vs hand-edited READMEs** — comments survive most editors but a
   user reformatting inside the markers triggers the candidate path, not data loss (T5
   tests it). Spec open point 3 stays open.
3. **Cloud-sync mtime churn** could make every run "changed": the sha check converts those
   to `touched` (one read, no LLM). If a real Box root still churns, the measurement in
   spec open point 6 decides whether an mtime-window debounce is needed.
4. **`[ingest]` extra boundary** (A3): a core-only install running a `files` root must fail
   with the friendly message, not an ImportError — T3/T7 test the guard.
5. **Description quality on real statements** is untuned by design; `INDEX_DESC_PROMPT_VERSION`
   exists so prompt changes re-describe everything once, from cache misses.
6. **Cost**: a first run over a large root is capped by `--maxFiles` (100) — the deferral
   `next` and the incremental sidecar make continuation safe; the live check measures the
   real cost before the defaults are frozen (spec open point 2).

## Could not verify from the code

- The frontmatter reader's exact name/location (A4 — T5/T6 pin it; `note_output.py` and
  `ingest.py` both have one).
- The backfill cost-estimate helper's name (A7 — T8 pins it in `ingest_plan.py`).
- Whether `setup`'s schema seeding has a manifest that a new file must join
  (`test/test_setup*.py` will say).
- The text-suffix list's fit for real roots (constant in `walk.py`, tuned with the live
  check).
- Whether `test_cli_conventions` objects to `--maxFiles` on a tier-1 writer (it should not —
  camelCase is the only rule; T7 runs it red-first anyway).

## What can run in parallel

- **T1**, **T2** and **T3** are independent (T3 stubs conversion; T2 needs T1's
  `RootConfig` for ignores only — build T1 first or inline the tuple).
- **T5** depends on T2 (sidecar classify) + T3 (the seam shape); **T6** depends on T2 + A4.
- **T4** needs T2 + T3 + T5's reader for `readme` mode; run its `files`-mode half as soon as
  T2/T3 land.
- **T7** touches `cli.py`/`cli_conventions.py` — after T4–T6, one edit.
- **T8** last.
