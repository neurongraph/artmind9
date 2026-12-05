# Preprocess stage — implementation plan

Date: 2026-12-05. Spec: `docs/superpowers/specs/2026-12-05-preprocess-stage-design.md`.
Branch `dev/preprocess-stage` (worktree `.claude/worktrees/preprocess-stage`). Status: **approved
2026-12-05 with A1-A6; implemented** (amendments folded into the spec).

Test command: `uv run --group dev pytest test/ -q -p no:cacheprovider` (full suite), or the named
files while iterating. Every test uses invented names only (Marlo/Marlowe, Jonn/John, Priya/Pria,
Teodor/Theodore) and invented text. Nothing is read from a real vault.

---

## 0. Spec amendments I propose (need your yes before the tasks that depend on them)

Found while reading the code. The plan below assumes **A1–A6 are accepted**; each says what changes
if you reject it.

**A1. Version guard: use both the view rule and the topic-plan rule.** The spec says "refused on
load ... fingerprint recorded beside `version`". That is the *topic plan* pattern
(`topics/plan.py` `check_version`: `built.version` + `built.fingerprint`, checked on load). The
*view* pattern (`kg_views/store.py` `save_view`) checks only at save time, against the saved copy,
and stores no fingerprint. Recipes are edited by hand in place, as topic plans are, so a save-time
check alone misses an in-place edit. Proposal: `preprocess save --path DRAFT` copies `save_view`
exactly (draft vs saved copy: refuse a downgrade, refuse a changed fingerprint without a bump, no
force flag, atomic `write_dir_atomic`), **and** writes a `saved: {version, fingerprint}` block into
the stored `preprocess.yaml`, which `load_recipe` checks the way `plan.check_version` does. The
fingerprint covers the definition (minus `saved:`) and every prompt file's bytes. If rejected: only
the view rule, and an in-place edit is not caught.

**A2. CLI shapes follow `views`.** `preprocess save NAME` → `preprocess save --path DRAFT` (the
name comes from the draft, as `views save`). `preprocess validate [NAME | --path DRAFT]`.
`preprocess test (NAME | --path DRAFT) --file PATH --domain D`: the `names` step needs a domain
(corrections, narrator, known names), which the spec's signature omits.

**A3. Where `reject` is remembered.** The spec says "remembered" but not where. Proposal: a
`name_rejections: [heard, ...]` list in the same plan config file, case-folded, validated with
`name_corrections` (a heard spelling cannot be both approved and rejected). Approving a rejected
spelling removes it from the list. `names list` and the proposal step skip rejected spellings.

**A4. A document never preprocessed has its raw text as its body.** The spec says a document with
no `raw.md` "cannot be re-prepared". But a document converted before this stage, or while its
domain was unbound, was never preprocessed: its `conversion.json` has no `preprocess` block, so its
stored body *is* the converter's output. Proposal: `ingest preprocess` treats "no `raw.md` and no
`preprocess` block" as raw = stored body (writing `raw.md` from it first). Only "has a `preprocess`
block but no `raw.md`" (someone deleted it) is reported and skipped. This is what lets you bind a
domain to a recipe and then prepare transcripts already ingested. If rejected: binding only
affects new conversions.

**A5. `raw.md` only when a recipe is bound.** §3 says the body is saved "before the stage runs".
Writing it for every conversion would add a file to every unbound document and break the rule that
an unbound domain is byte-for-byte unchanged. Proposal: write `raw.md` only when a recipe is bound
for that domain and source type (A4 covers later binding).

**A6. Re-conversions run the stage.** Two paths convert an unchanged source again: `--reextract` of
a `.docx` (`reconvert_docx`), and the fallback when the stored markdown is not the body last
extracted. If the stage did not run there, the raw body would replace the prepared one and bump the
version. Proposal: every conversion in `_ingest_binary_derived` runs the stage; the LLM cache makes
an unchanged recipe cost no call and give back the same body. `_reextract_converted_binary`
(stored markdown reused) runs no stage, as the spec says.

**Smaller points (I'll do these unless you say otherwise):**

- **Cache key per call.** §6 keys the cache by "the step's input sha". For `per_paragraph` I key
  each call by *its paragraph's* sha (+ recipe name, version, step id, prompt sha, model), so an
  approved correction in one paragraph re-runs one call, not all. Same key shape for `whole`.
- **Per-paragraph fallback.** For `per_paragraph`, the fidelity check runs per paragraph and a
  failing paragraph keeps its input; the record counts `fell_back_paragraphs`. `fell_back: true` is
  then reserved for a whole step that fell back (`whole` mode, or every call failed). The spec
  says the step's output is dropped, which throws away good paragraphs for one bad one. Say if you
  want the spec's step-level rule.
- **`keep_capitalised` exception.** "Except words replaced by an applied correction" only matters
  when a `names` step comes *after* an LLM step (a step is checked against its own input, which
  already holds the corrections when `names` ran first). I implement it as stated (the set of
  `from` spellings of corrections applied so far in this run), and the skill recommends `names`
  first.
- **`domains validate` binding check lives outside `validate_schema`.** `setup` calls
  `validate_all_or_raise`, so an error there would make `setup` refuse a vault whose recipe folder
  has not been pulled yet. The *shape* of the key (`preprocess` a map of string to string) goes in
  `validate_schema`, like `graph_extraction`'s type check. Recipe existence, `applies_to` and the
  recipe's own validation go in a separate report, like `property_references` ("Here only, never in
  `setup`"), under a new JSON key `preprocess_bindings`.
- **`job-status` summary** needs a `preprocess TEXT` column on `ingestion_job_files` (`db.py`
  migration, as `page_check`), written by `jobs.update_job_file_status`, and shown only when
  present, so the plugin fixtures (`ingest-job-status.*.json`) do not change.
- **Image sources.** Images go through `_ingest_binary_derived` too; the binding works for
  `png`/`jpg` like any suffix. No special case.

---

## Task order and dependencies

```
T1 name_correction (pure) ──┐
T2 domain_config ───────────┼─► T5 names step ─┐
T3 recipe model/store ──────┤                  ├─► T7 runner ─► T8 wiring ─► T9 ingest preprocess + plan
T4 schema binding ──────────┘   T6 llm steps ──┘                    │
                                                                    └─► T10 CLI preprocess ─► T11 docs/skill ─► T12 full suite
```

---

### T1. `artmind/name_correction.py` — pure functions

**Files:** new `artmind/name_correction.py`; new `test/test_name_correction.py`.

Constants at the top: `PROPOSE_MIN_RATIO = 0.80`, `PROPOSE_SKELETON_MIN_RATIO = 0.60`,
`PROPOSE_MIN_OBSERVATIONS = 2`, `PROPOSE_CANDIDATES = 3`, a small `SENTENCE_START_WORDS`
frozenset (the, this, that, then, when, today, yesterday, ...).

Functions (no I/O, no Neo4j, no LLM):

- `apply_corrections(text, corrections: dict[str, tuple[str, str]]) -> tuple[str, list[dict]]`
  — `corrections` is `{heard_casefold: (canonical, class)}`. One regex alternation, longest heard
  first, `re.IGNORECASE`, whole word: `(?<![\w])` ... `(?![\w])` with internal whitespace as `\s+`.
  One pass, so a replaced name is never replaced again. The replacement copies the first letter's
  case of the matched text. Returns the new text and `[{from, to, class, at}]` (`at` = offset in
  the *input* text).
- `skeleton(s) -> str` — case-fold, digraphs `bh→b dh→d kh→k ph→f th→t sh→s`, `w→v`, `z→s`, drop
  vowels and `h`, collapse repeats.
- `candidate_phrases(text, known: set[str]) -> dict[str, list[int]]` — `{phrase as written: [offsets]}`
  from `canonicalize.note_phrases` (the candidate set), located by a word-boundary scan for offsets;
  minus a one-word phrase in `SENTENCE_START_WORDS`, minus any phrase whose case-fold equals a known
  name or alias.
- `propose(phrases, known_names: list[KnownName], rejected: set[str]) -> list[dict]` — `KnownName`
  = `(name, entity_class, aliases, observations)`. Compares each phrase with every known name (and
  aliases, and for a multi-word name its no-space form) by `difflib.SequenceMatcher` ratio on
  case-folded text. Qualifies at ratio ≥ 0.80, or skeleton equal/near and ratio ≥ 0.60; entity
  needs ≥ 2 observations; skeleton match ranks above a plain one at equal ratio. Keeps ≤ 3
  candidates per phrase, best first. Skips rejected spellings. Returns
  `[{heard, candidates:[{name, class, score}], at}]`.

**Failing tests first** (`test/test_name_correction.py`, invented names):

- whole word: `Marlo` → `Marlowe` in "Marlo came", but "Marlowe came" and "Marlotte" untouched;
- case: "marlo" → "marlowe", "MARLO" → "Marlowe"; possessive "Marlo's" → "Marlowe's" and "Marlo’s";
- multi-word heard spelling across a line break; corrections never chain (a → b, b in text stays);
- offsets in records point into the input;
- sentence-initial "Then" never proposed; a phrase equal to a known alias never proposed;
- proposal at ≥ 0.80 for `Jonn` vs `John` (2 observations); none for a 1-observation entity; none
  below threshold; skeleton-only qualifier (`Teodor` vs `Theodore`) above 0.60;
- **namesake cases (§5.3)**: one existing `Marlowe`, text says `Marla` (a different person) — the
  result is a *proposal*, and `apply_corrections` with no learned correction leaves the text
  byte-identical; with near-namesakes `Pria` and `Priya` in the graph, `Priyah` gets both as
  candidates, best first;
- no-space multi-word: `Annmarie` proposes `Ann Marie`;
- empty known names → no proposals; rejected spelling → no proposal.

**Verify:** `uv run --group dev pytest test/test_name_correction.py -q -p no:cacheprovider`.

---

### T2. `domain_config`: `name_corrections` and `name_rejections`

**Files:** `artmind/domain_config.py`; new `test/test_domain_config_corrections.py` (existing
narrator tests stay where they are; check `git grep -l "domain_config" test/` first and extend the
existing file if there is one).

- `name_corrections(domain) -> dict[str, dict[str, str]]` (`{CLASS: {heard: canonical}}`) and
  `name_rejections(domain) -> list[str]`, both via `config_file` (child inherits parent's file, most
  specific wins). Class keys normalised by `_class_name` (its message mentions "narrator
  entity_class"; generalise the message with a `what` argument, keeping the narrator text
  identical — an existing test may assert it).
- `check_corrections(corrections, rejections, source)` raises `DomainConfigError` naming the pair:
  heard spelling equal (case-folded) to a canonical name anywhere; same heard spelling to two
  different names across classes; a canonical name that is itself a heard spelling; a spelling both
  approved and rejected; non-string or empty values.
- `corrections_index(domain) -> dict[str, tuple[str, str]]` — the flat `{heard_casefold: (name,
  class)}` T1 consumes.
- `write_name_correction(domain, heard, name, cls, *, dry_run)` and
  `write_name_rejection(domain, heard, *, dry_run)`: write to the **domain's own** file when it
  exists, else the file `config_file` resolves (the parent's), else create the domain's own file;
  the target path is returned so the dry run can show it. Read whole YAML, change one key, validate
  the result with `check_corrections`, write atomically (temp file in the same dir + `os.replace`,
  as `table_metadata` does). Every other key survives (YAML comments do not; same as
  `table_metadata`, noted in the skill).
- `narrator()` unchanged.

**Failing tests first:** read both keys; parent inheritance; child file wins; class normalised
(`person` → `PERSON`); each refusal names the pair; unreadable file → `DomainConfigError`;
malformed `name_corrections` (a list) → `DomainConfigError`; write keeps `narrator` and an unknown
key; write is atomic (patch `os.replace` to raise → original file intact, no temp file left);
approve after reject removes the rejection; narrator tests still pass.

**Verify:** the new file plus `git grep -l narrator test/ | xargs` run.

---

### T3. Recipe model and store, with the version guard

**Files:** `paths.py` (`DOMAIN_PREPROCESS_DIR = ARTMIND_HOME / "domains" / "preprocess"`);
new package `artmind/preprocess/` with `__init__.py`, `model.py`, `store.py`; new
`test/test_preprocess_store.py`. Check `test/conftest.py` for how `DOMAIN_VIEWS_DIR` /
`DOMAIN_TOPIC_PLANS_DIR` are repointed and add the new path the same way.

- `model.py`: `RecipeError(ValueError)`, `NAME_RE` (lowercase, digits, hyphens — `journal-voice-note`),
  frozen `RecipeSpec(name, version, description, applies_to, steps, saved)`, `StepSpec(id, kind,
  mode, prompt, check, names)`. `parse_recipe(data, folder_name)` checks: required keys; name equals
  folder; version positive int; `applies_to` non-empty list of `audio` or a lowercase suffix;
  step ids unique and `[a-z0-9_-]+`; `kind` in `{names, llm}` (`code` → "reserved, not built yet");
  `llm` needs `mode` in `{per_paragraph, whole}` and `prompt`; `check` keys only `max_shrink`
  (0 < x < 1), `keep_numbers`, `keep_capitalised` (bools); `names:` only on a `names` step, a list
  of strings. `expand_applies_to(applies_to)` → set of suffixes (`audio` → `AUDIO_SUFFIXES`
  without dots). `fingerprint(spec, prompt_bytes: dict[str, bytes])` → sha256[:16] of the
  definition (without `saved`) + each prompt file's name and bytes, sorted. `check_version(spec,
  prompts)` copies `topics/plan.check_version` (no `saved` → nothing to check).
- `store.py` copies `kg_views/store.py`: `recipes_dir()` read at call time, `check_name`,
  `load_recipe_dir(path, guard=True)` (reads yaml + every prompt a step names; a missing prompt is
  an error), `load_recipe(name)`, `recipe_folders()` (skip hidden and `is_scratch`), `list_recipes()`,
  `save_recipe(draft_dir, dry_run)` (the `save_view` guard against the saved copy, then
  `write_dir_atomic` with yaml + prompts, the stored yaml gaining `saved: {version, fingerprint}`;
  `Effect` with `Change("preprocess_save", ...)`, `reversible` only for a new recipe, `undo`
  `artmind preprocess delete NAME`, `travels`), `delete_recipe(name, dry_run)`. A draft that itself
  carries a `saved:` block has it ignored and replaced.

**Failing tests first:** load a valid recipe; each parse error; `code` kind refused; missing
prompt file; `audio` expands to the audio suffixes; save new → `saved` written; save changed
without bump → refused naming the bump; downgrade → refused; same content same version → allowed;
**in-place edit of the stored yaml or a prompt without bump → `load_recipe` refuses**; bump in
place → loads (fingerprint mismatch with a higher version is fine, as for plans); dry run writes
nothing and returns `dry_run: true` + `effect`; delete; a crashed save is healed by `recover`.

**Verify:** `test/test_preprocess_store.py`.

---

### T4. Schema binding

**Files:** `artmind/schema_validate.py`; `artmind/cli.py` (`domains validate` only);
new `test/test_preprocess_binding.py`.

- `preprocess_binding(schema) -> dict[str, str]` — the one reader of the key (like
  `graph_extraction_enabled`); `{}` when absent.
- `domain_preprocess_recipe(domain, source_type) -> str | None` — the domain's **own** schema file
  only (no inheritance, as `domain_graph_extraction`); a key equal to the suffix wins over `audio`.
  Missing/unreadable schema → None.
- `validate_schema`: `preprocess` present and not a `{str: str}` map → error (so `setup` refuses a
  malformed key, as it does a non-bool `graph_extraction`).
- `preprocess_binding_report(domain, schema) -> {"errors": [...], "warnings": [...]}`: recipe
  missing; recipe fails `load_recipe` (message passed through); source type not in the recipe's
  expanded `applies_to` → errors; a source type that is not `audio` and not in
  `ingest.SUPPORTED_SUFFIXES` → warning. Also warns on a `name_corrections` class the schema does
  not declare (spec §5.4), when the domain's config file is readable.
- `domains validate`: call it after `property_references` for the same `names`, add
  `"preprocess_bindings": {domain: report}` to the JSON (only domains with something to say), print
  `WARN`/`ERROR` lines, include its errors in `ok`.

**Failing tests first:** reader returns the map / `{}`; child does not inherit; suffix beats
`audio`; malformed key is a `validate_schema` error; each report error/warning; `domains validate`
JSON carries `preprocess_bindings` and exits non-zero on a missing recipe; **`setup`'s
`validate_all_or_raise` does not fail on a missing recipe** (only on a malformed key).

**Check:** whether any plugin fixture or test snapshots `domains validate` JSON (`git grep -n
"schema_warnings" test/ obsidian/`). The new key is additive; if a snapshot compares the whole
payload, update it in this task.

**Verify:** `test/test_preprocess_binding.py`, `git grep -l "domains.*validate" test/` files.

---

### T5. The `names` step (graph read + T1 + T2)

**Files:** new `artmind/preprocess/names_step.py`; new `test/test_preprocess_names_step.py`.

- `known_names(session, *, domain, schema) -> list[KnownName] | None` — one read query over
  `canonicalize.named_classes(schema)` entities in the domain family (the `_EXACT_VOCAB_CYPHER`
  domain predicate without the phrase filter), returning name, class, aliases,
  `_observation_count`, capped (`KNOWN_NAMES_LIMIT = 5000`, ordered by observations). Returns
  `None` on any exception (logged), which the record reports as `skipped: "graph unreachable"`.
- `run_names_step(text, *, domain, schema, step, session_factory)` →
  `(text, record, details)`: corrections from `domain_config.corrections_index` applied first
  (always, even with no graph); then proposals against known names + narrator name/aliases
  (`domain_config.narrator`) + `step.names`, skipping `name_rejections`. A `DomainConfigError`
  is **not** swallowed: it fails the stage with that message (the user's file is broken; silently
  skipping their corrections would be worse) — the runner (T7) turns it into a stage fallback
  with the reason, so the ingest still continues with the raw body. Record:
  `{"id", "corrections": n, "proposals": n, "skipped": None | reason}`; details: the
  correction and proposal lists for `preprocess.json`.
- The session comes from `graph_query.read_session` via an injected factory, so tests pass a
  recorder.

**Failing tests first:** with a fake session returning invented entities: corrections applied and
proposals made; session raising → corrections still applied, no proposals, `skipped` says why; the
Cypher sent carries `classes` = named classes and the domain (assert on params, CLAUDE.md §3);
narrator name counts as known; empty graph + `names: [...]` in the step still proposes; rejected
spelling not proposed.

---

### T6. LLM steps

**Files:** new `artmind/preprocess/llm_step.py`; new `test/test_preprocess_llm_step.py`.

- `split_paragraphs(text) -> list[Paragraph(stamp, body, sep)]` on blank lines, preserving the
  exact separators so an all-fallback run rejoins to the input byte for byte; a leading
  `[HH:MM:SS]` (regex as `audio_convert` writes it — read that module for the exact form) is held
  out and restored.
- `render_prompt(template, text, proposals, names)` — `{text}`, `{proposals}`, `{names}`
  placeholders (`str.replace`, not `format`, so braces in text are safe).
- `_preprocess_llm(model, prompt) -> str | None` — the single seam tests stub (conftest-style,
  like `_stub_summary_llm`): `extraction.call_llm(model, prompt)`, any exception → None.
- Cache: `LOGS_DIR / "preprocess-cache" / f"{sha}.json"`, sha over (recipe name, version, step id,
  prompt sha, model, call input). Read before calling; write after a successful call (atomic).
- `check_fidelity(inp, out, check, corrected_from) -> str | None` (reason or None): numbers
  (`\d+(?:[.,]\d+)*`) multiset subset; capitalised words case-folded subset minus `corrected_from`;
  `len(out) >= (1 - max_shrink) * len(inp)`.
- `run_llm_step(text, step, prompt, *, recipe, model, proposals, names, corrected_from)` →
  `(text, record)`; `whole` over `PREPROCESS_WHOLE_MAX_CHARS` (24,000) → input kept,
  `fell_back: true, reason: "too long for a whole step"`, no call. Record `{"id", "calls",
  "cached", "fell_back", "fell_back_paragraphs"?, "reason"?}`.

**Failing tests first** (fake `_preprocess_llm` that records prompts): per-paragraph — one call
per paragraph, each prompt contains only its paragraph and never the stamp, stamp restored; a
paragraph the fake drops (returns "") falls back alone; whole-mode size refusal makes no call;
second run with the same input is all cache hits and makes **zero** calls; changing the prompt
file or model misses the cache; numbers lost → fallback with "numbers lost: N"; capitalised word
lost → fallback, except a `corrected_from` word; shrink beyond limit → fallback; provider error
(None) → fallback, never raises; all-fallback output equals input byte for byte.

---

### T7. Runner

**Files:** new `artmind/preprocess/run.py`; new `test/test_preprocess_run.py`.

- `recipe_for(domain, source_type) -> LoadedRecipe | None` (T4 reader + T3 load; a load error
  raises `RecipeError`).
- `run_recipe(raw, recipe, *, domain, schema, model, session_factory) -> PrepResult(body,
  record, details)`: steps in order; `names` steps feed their proposals and known names to later
  LLM steps and their `from` spellings to `corrected_from`. Any exception inside a step (including
  `DomainConfigError`) → that step's input kept, record `fell_back: true` + reason. Record =
  `{"recipe", "version", "model", "steps": [...], "raw_sha256"}` (no text). `details` =
  `{"corrections": [...], "proposals": [...]}`.

**Failing tests first:** two-step recipe order; a step that raises leaves the input; record has
no document text (assert no paragraph substring appears in `json.dumps(record)`); raw_sha256 is of
the raw input.

---

### T8. Wiring into `_ingest_binary_derived`

**Files:** `artmind/ingest.py`; `artmind/jobs.py`, `artmind/db.py`, `artmind/worker.py` (the
`preprocess` column, as `page_check`); `artmind/cli.py` `job-status` only if it formats
`page_check` itself (check); new `test/test_ingest_preprocess.py`; extend
`test/test_ingest_binary_derived.py` only for the unchanged-path proof if its fixtures fit
better there.

Change, right after `body, err = _convert_binary_via_docling(...)` succeeds and before
`decide_version`:

```python
prep = _preprocess_body(body, source, effective_domain, key, text_model?)  # None when unbound
if prep is not None:
    body = prep.body
```

- `_preprocess_body`: `recipe_for(effective_domain, suffix)`; `None` → return `None` and **touch
  nothing** (no file, no log line above debug). Bound: write `<key>_chunks/raw.md` atomically
  (raw body), run the recipe, write `<key>_chunks/preprocess.json` (details) atomically, return
  the result. A `RecipeError` (bound recipe now missing/invalid) → log a warning, keep the raw
  body, record `{"recipe": name, "error": "..."}` — never fail the file (spec §2).
- Model: read inside the stage from `config.env` with the existing helper,
  `resolve_llm_model(load_env())` (`utils/functions.py`: `ARTMIND_KG_LLM_MODEL`, default per
  `ARTMIND_KG_LLM_PROVIDER`), exactly as `ingest summarise` already does in `ingest.py`. This is
  the same model `ingest sync` (`cli.py`) and the worker (`worker.py`) hand to extraction, so no
  model is passed through `ingest_file` and no caller's signature changes. No new env var, no
  `model:` key in a recipe. The provider is `ARTMIND_KG_LLM_PROVIDER` via `extraction.call_llm`,
  so CLAUDE.md §5 (`ANTHROPIC_BASE_URL` shadowing for `ibm_ica`) applies to the stage as it does to
  extraction. A test asserts the record's `model` equals `ARTMIND_KG_LLM_MODEL` from a patched env.
  `ingest_plan`, `preprocess test` and `ingest preprocess` resolve it the same way.
- Sidecar: `sidecar["preprocess"] = prep.record` next to `conversion`; `file_result["preprocess"]
  = {"steps": n, "fell_back": [ids], "proposals": n, "corrections": n}`.
- `_reextract_converted_binary`: carry the previous `preprocess` block forward exactly as it
  carries `conversion` (else a re-extraction erases the record). No stage runs.
- `_persist_chunks` and `_reset_extraction_cache`: no change (confirmed: they touch only
  `chunk_*.md`/`chunks_meta.json` and `kg/<domain>/<doc>/chunks/<sha>`). A test asserts
  `raw.md` and `preprocess.json` survive `_persist_chunks`.
- `jobs.update_job_file_status(..., preprocess=)`, `db.py` `ALTER TABLE ... ADD COLUMN
  preprocess TEXT`, `worker.py` passes `result.get("preprocess")`, job-status shows the key only
  when set.

**Failing tests first** (mock `_convert_binary_via_docling` to return a fixed invented transcript,
fake graph session, stub `_preprocess_llm`):

1. **Unbound domain is byte-for-byte unchanged:** run the same conversion with the current code
   path and assert the written markdown, `conversion.json` (minus `ingested_at`/`source_commit`)
   and the set of files in `<key>_chunks/` are identical to a run with preprocessing code present
   but no binding; assert `_preprocess_llm` and the session factory were never called and no
   `raw.md`/`preprocess.json` exists.
2. Bound domain: stored markdown is the prepared body; `raw.md` is the raw body; `conversion.json`
   has the `preprocess` block; `preprocess.json` has the correction records; `file_result` has the
   summary.
3. Re-ingest of an unchanged source is `no_op` (no stage, no call).
4. Changed source, same prepared result → version does not bump (`decide_version` on the
   prepared body).
5. `--reextract` of a bound audio file: `_reextract_converted_binary` runs, zero stage calls,
   stored markdown unchanged, `preprocess` block carried forward.
6. `.docx` re-extraction of a bound domain (A6): stage runs, all cache hits, zero LLM calls,
   version unchanged.
7. Bound recipe missing → raw body used, warning, `error` in the record, file `ok`.
8. Job file row stores and job-status shows the summary; an unbound file's row has none.

**Verify:** the new file + `test/test_ingest_binary_derived.py test/test_ingest_conversion.py
test/test_document_key.py test/test_ingest_extract_kg_retry.py test/test_ingest_pending.py`.

---

### T9. `artmind ingest preprocess` and the plan estimate

**Files:** `artmind/ingest.py` (a `reprepare` path), `artmind/ingest_plan.py`, `artmind/cli.py`
(`ingest preprocess` command + `COMMAND_GROUPS` "Graph building"), `artmind/cli_conventions.py`
(`"ingest preprocess": 1`), new `test/test_ingest_preprocess_cmd.py`,
new `test/test_dry_run_ingest_preprocess.py`, extend `test/test_dry_run_ingest_sync.py`.

- `ingest_file(..., reprepare=False)` → `_ingest_binary_derived(..., reprepare=True)`: when the
  source is unchanged and bound, take the raw text from `raw.md` (or, per A4, the stored body when
  there is no `preprocess` block), skip `_convert_binary_via_docling`, run the stage, and continue
  down the ordinary path (`decide_version` → `write_document` → chunks → sidecar). If the prepared
  body equals the stored body, return `no_op` (nothing written). The conversion record is carried
  forward (no conversion ran).
- `ingest preprocess [--domain D] [--match GLOB] [--stageOnly] [--dryRun] [--compact]`: lists
  registered converted documents of the domain(s) (registry rows whose path is under
  `MARKDOWNS_DIR`, source from `conversion.json` `source_path`), filters by `--match` on the
  source's vault path, runs each through the same per-file driver `ingest sync` uses
  (`ingest_file` → `ingest_to_kg`, deferred rebuild, one rebuild at the end). Refuses while the
  ingest worker runs (as `backfill-properties` does — reuse its check). Reports `prepared`,
  `unchanged`, `skipped: [{path, reason}]` (missing raw, unbound, source missing).
- `ingest_plan`: `preprocess_calls(recipe, raw_text | None, est_chunks) -> (calls, estimated)`;
  `plan_file` adds them to a binary's `llm_calls` when bound (estimated: per-paragraph steps × est
  chunks, + 1 per whole step; exact from `raw.md` paragraphs when present). A bound domain whose
  recipe fails to load raises in `plan_file`, which `plan_sync` already turns into an `errors`
  entry. `effect_for` summary adds "; transcripts are sent to the configured provider for
  preprocessing" when any planned file has preprocess calls. Unbound: plan output byte-identical
  (test).
- Dry run of `ingest preprocess` is tier 1: plans every document (raw available? prepared body
  would change? — computed only from cache hits; a document whose result needs an uncached call
  is counted as "would call the provider", without calling), returns the `effect`
  (`document_reprepare` change, `llm` calls and model, `reversible: false`, `travels: true`,
  records `.artmind/data/markdowns/...`).

**Failing tests first:** re-prepares from `raw.md` after an approved correction → body changed,
version bumped, re-extracted; unchanged body → `no_op`, no version bump; missing `raw.md` with a
`preprocess` block → reported, untouched; A4 case → `raw.md` written from stored body then
prepared; unbound document → skipped; dry run sends no write Cypher, writes no file, calls no LLM
(`test/_dry_run.py`, `_neo4j_recorder.py`); `ingest sync --dryRun` of a bound audio file counts
estimated preprocess calls and says the text goes to the provider; unbound plan unchanged.

---

### T10. `artmind preprocess` CLI

**Files:** `artmind/cli.py` (new group, `COMMAND_GROUPS` entry — top level under "Ingestion":
`["ingest", "preprocess"]`, and an `"artmind preprocess"` sub-table plus `"artmind preprocess
names"`), `artmind/cli_conventions.py` (`"preprocess save"`, `"preprocess delete"`,
`"preprocess names approve"`, `"preprocess names reject"`: tier 1), new
`artmind/preprocess/proposals.py` (aggregation for `names list`), tests
`test/test_cli_preprocess.py`, `test/test_dry_run_preprocess_save.py`,
`test/test_dry_run_preprocess_delete.py`, `test/test_dry_run_preprocess_names_approve.py`,
`test/test_dry_run_preprocess_names_reject.py`.

- `validate [NAME | --path DRAFT]` (all when none; exit 1 on any invalid), `test (NAME | --path)
  --file PATH --domain D [--dryRun]`: `--file` is a converted source (its `raw.md`, or A4's stored
  body) or a `.md` file taken as raw text; prints counts (paragraphs, chars raw vs prepared,
  corrections, proposals), the record and the details; never writes the document. `--dryRun`
  prints the steps and call count, no call. Without `--dryRun` it calls the provider and writes
  only the cache. **Check first** whether `test_cli_conventions` objects to a `--dryRun` on a
  command outside `WRITE_COMMANDS`; if so, put `preprocess test` in the contract test's
  `_READ_ONLY` with the reason ("writes only the LLM cache") or drop its `--dryRun` in favour of a
  `--plan` flag — I'll report which.
- `save --path DRAFT [--dryRun]`, `delete NAME [--dryRun]` → T3.
- `names list [--domain D]` (read-only): reads every `preprocess.json` of the domain's documents,
  groups by heard spelling (case-folded) → `{heard, count, documents, candidates}`, minus approved
  and rejected spellings; `rows_total`/`truncated` per the capped-listing convention. Prints
  document keys, never text.
- `names approve HEARD --as NAME --class C --domain D [--dryRun]` (`--as` → Python `as_name`):
  T2 write; `effect` says which file changes, that later conversions apply it, and names
  `artmind ingest preprocess --domain D` in `next` for earlier documents; `reversible: true` with
  no `undo` command (edit the file) unless you want `names unapprove` (not in the spec; not
  planned).
- `names reject HEARD --domain D [--dryRun]`: T2 write (A3).
- Errors (`RecipeError`, `DomainConfigError`) → `ClickException` (exit 1).

**Failing tests first:** the contract test (`test/test_cli_conventions.py`) and
`test/test_cli_guide.py` fail until the group is routed and the writers are listed — run them
first to see them red. Then each command's JSON; each tier-1 dry run asserts no file written and
the `effect` block; `approve` then `names list` hides the spelling; `test` with a stubbed
provider prints counts and calls the stub once per paragraph.

**Plugin fixtures:** none of these commands has a fixture, and job-status adds a key only when
present, so I expect no regeneration. I'll confirm with
`ARTMIND_REGEN_PLUGIN_FIXTURES=1 uv run --group dev pytest test/test_plugin_fixtures.py` and
`git diff --stat obsidian/` (expect empty), then `just obsidian-plugin-test` only if a fixture
changed.

---

### T11. Skill, docs, CLAUDE.md

**Files:** new `artmind/skills/artmind-create-preprocess/SKILL.md` (+ `references/recipe_format.md`),
modelled on `artmind-create-view`: draft folder → `preprocess validate --path` → `preprocess test
--dryRun` → explicit yes before `preprocess test` (text leaves the machine) → `save` → bind in the
schema → `domains validate`; then the proposal loop (`names list` → approve/reject →
`ingest preprocess --dryRun` → yes → run). Recommends `names` first, notes that writes drop YAML
comments in the plan config. Also: `artmind-ingestion-helper` gets a short "preprocess" section;
`artmind/skills/artmind-create-schema` mentions the `preprocess:` key. `CLAUDE.md`: one table row
for `artmind/preprocess/` + `name_correction.py` (privacy line: `raw.md`, `preprocess.json` and the
cache hold private text; transcript text goes to the provider), and the routing quick reference.
`docs/INSTALL.md` untouched (no new dependency). Spec status line → "implemented" and the accepted
amendments folded in (only after you approve them). New skills reach the checkout via
`just dev-refresh-skills` — I will **not** run `artmind init`/`setup`; I'll tell you what to run.

**Verify:** `test/test_cli_conventions.py` (it scans skills for option spellings),
`test/test_skills*.py` if present.

---

### T12. Full suite and report

`uv run --group dev pytest test/ -q -p no:cacheprovider`, reported verbatim (pass/fail counts and
any failure output). Then a privacy sweep of the diff: `git diff master --stat` and
`git diff master | grep -iE` for a list of the invented names only, to confirm no other proper
names slipped in (I'll read every added test fixture string once).

No commit until you ask.

---

## Risks

1. **The byte-for-byte guarantee** rests on `_preprocess_body` returning before any side effect
   when unbound. The T8 test compares full output trees; it must not be weakened to "same body".
2. **`setup` refusal.** If the binding check leaked into `validate_schema`, a vault pulled before
   its recipe folder would refuse `setup`. T4 tests that it does not.
3. **Re-conversion paths (A6).** If A6 is rejected, a `.docx` `--reextract` in a bound domain
   replaces the prepared body with the raw one. Only `.docx` and the "stored body not last
   extracted" fallback are affected.
4. **Model choice (resolved).** The stage reads `ARTMIND_KG_LLM_MODEL` / `ARTMIND_KG_LLM_PROVIDER`
   from `config.env` through `resolve_llm_model(load_env())`, as `ingest summarise` does; no
   signature changes. Remaining risk: a Claude Code shell's `ANTHROPIC_BASE_URL` shadows the
   `ibm_ica` endpoint (CLAUDE.md §5). In the stage that means every LLM step falls back and the raw
   text is kept (the step never fails the ingest), and the record says why.
5. **Proposal quality on real data** is untested here by design (spec §11). Thresholds are
   constants; tuning needs your transcripts outside the repo.
6. **Fidelity check false positives.** `keep_capitalised` will flag a model that correctly
   lowercases a sentence-initial word it moved. Per-paragraph fallback limits the damage; the
   record shows the rate.
7. **`ingest preprocess` bumps versions** for every document whose body changes (spec open point
   1). Running it after a recipe tweak creates a new version of every bound document.
8. **YAML comments** in the plan config are lost on write (`yaml.safe_dump`). Same as
   `table_metadata`; documented, not fixed.
9. **Cache growth.** `logs/preprocess-cache/` is never pruned (spec). Per-paragraph keys (my
   proposal) make more, smaller files.

## Could not verify from the code

- The exact `[HH:MM:SS]` paragraph format and whether a `**speaker:**` prefix follows it: I'll read
  `audio_convert.py` at T6 and match its writer, not the spec's prose.
- Whether `test_cli_conventions` permits `--dryRun` on a non-write command (`preprocess test`) — T10.
- Whether any test snapshots the whole `domains validate` payload — T4.
- How `job-status` renders `page_check` (CLI vs `jobs.py`) — T8 copies whatever it finds.
- §5.3's measurements (made on private data; I take them as given and did not look).

## What can run in parallel

Files do not overlap between these groups, so they can be built side by side (each runs its own
test files; the full suite runs once at the end):

- **T1** (`name_correction.py`), **T2** (`domain_config.py`), **T3** (`paths.py`,
  `artmind/preprocess/model.py`, `store.py`, conftest path line) and **T6**
  (`artmind/preprocess/llm_step.py`) are independent of each other. T3 and T6 both create
  `artmind/preprocess/__init__.py`: create it once in T3 and have T6 start after T3's package
  exists, or have both leave it empty.
- **T4** needs T3 (it loads recipes) but touches only `schema_validate.py` and the `domains
  validate` block in `cli.py`.
- **T5** needs T1 + T2; **T7** needs T5 + T6; **T8** needs T7; **T9** needs T8.
- **T10** touches `cli.py` and `cli_conventions.py` like T9, so T9 and T10 run one after the other
  (or T10's `save/delete/validate` part right after T3, and its `names` part after T2 + T7, in
  separate edits of `cli.py` that never run at the same time).
- **T11** last.
