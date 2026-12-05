# Preprocess stage — design

Date: 2026-12-05. Status: **implemented** on branch `dev/preprocess-stage`, with the amendments
of the plan (`docs/superpowers/plans/2026-12-05-preprocess-stage.md` §0, A1-A6) folded in below.
§13 (note output, "path 3") is an amendment, **implemented** (2026-12-05; §13.11 records what
the build settled). The three ingestion paths
are explained side by side in [docs/ingestion-paths.md](../../ingestion-paths.md).
Builds on the audio transcription commit (`0eb7bc0c`, `artmind/audio_convert.py`).

## 1. Problem

A converted binary becomes markdown, and that markdown is the document: `decide_version`
hashes it, `_split_markdown` chunks it, `extract_kg` reads the chunks
(`_ingest_binary_derived`, `artmind/ingest.py`). Nothing sits between conversion and that
point, so what the converter produced is what the graph is built from.

For some sources that body is not good enough to extract from. A Whisper transcript has no
punctuation discipline, carries filler words, is one undifferentiated voice, and **mis-hears
proper nouns**. The last one does the most damage: a misheard name becomes a new entity
that no later note will ever match, and `canonicalize.py` cannot repair it, because it
works on names the model already extracted.

The same gap exists for other binaries (a scanned form, a deck whose tables need a
rewrite), so the answer should not be audio-specific.

## 2. Goals and non-goals

**Goals**

- A **preprocess stage** between conversion and versioning, applied to converted binaries,
  chosen per domain and source type, made of saved recipes.
- A **name-correction step**, deterministic and without an LLM, that applies approved
  corrections exactly and proposes the rest.
- **Learning**: approving a proposal makes every later transcript correct that name
  automatically.
- Raw converter output is kept, so a changed recipe or an approved correction re-processes
  without converting again.
- Failure never costs the document: a step that cannot run, or whose output fails its check,
  leaves its input unchanged and says so.

**Non-goals (first version)**

- Hinting Whisper with names (`initial_prompt`). A separate experiment; it needs a real
  recording to judge.
- Auto-correcting on a strong fuzzy match (§5.3 shows why not).
- Preprocessing vault-native markdown. A note is the user's own file under git; artmind
  keeps no derived copy of it.
- A review gate that holds ingestion. Review is on request (§9).
- Code steps in a recipe, and a Curate-tab pane for proposals. The recipe format leaves
  room for both.
- Changing what `entity_name_embedding` or canonicalization do.

## 3. Where the stage sits

```
convert ─► [raw.md saved] ─► preprocess ─► decide_version ─► write_document ─► chunk ─► extract_kg
```

In `_ingest_binary_derived`, after `_convert_binary_via_docling` returns `body` and before
`decide_version(body, baseline)`. The prepared text is the document body: versioned,
hashed, chunked. Chunk offsets point into it.

- **Applies to** converted binaries only (the `_ingest_binary_derived` path), whatever the
  source type. It is bound per source type (§4.2), so an unbound type is untouched.
- **Does not apply to** vault-native notes, structured tables, or an ad-hoc `.md` outside a
  vault.
- **Raw text**: when a recipe is bound (and only then: an unbound domain is byte-for-byte
  unchanged), before the stage runs, the converter's body is written to
  `<key>_chunks/raw.md` (`_chunks_dir(key)`). That folder is committed
  (`docs/stores-and-repos.md`), so the raw text travels with the vault. `_persist_chunks`
  removes only `chunk_*.md`, and `_reset_extraction_cache` moves
  `kg/<domain>/<doc>/chunks/<sha>`, not this folder, so neither disturbs `raw.md`.
- **`--reextract` and domain change** (`_reextract_converted_binary`) reuse the *stored
  markdown*, which is already the prepared body; they run no preprocessing and make no new
  LLM call. To re-prepare, use `ingest preprocess` (§8.2). A document converted before this
  stage, or while its domain was unbound, has no `preprocess` block in `conversion.json`: its
  stored body is still the converter's output, so `ingest preprocess` uses it as the raw text
  (writing `raw.md` from it). Only a document that was preprocessed and then lost its `raw.md`
  cannot be re-prepared, and says so.
- **Re-conversions run the stage.** A `.docx` `--reextract` and the "stored markdown is not the
  body last extracted" fallback convert again; the stage runs on that conversion, and the LLM
  cache gives back the same answers, so an unchanged recipe makes no call and keeps the version.
- **Model**: the extraction model from `config.env`, `resolve_llm_model(load_env())`
  (`ARTMIND_KG_LLM_MODEL`, default per `ARTMIND_KG_LLM_PROVIDER`), as `ingest sync` and
  `ingest summarise` resolve it. No new setting.

## 4. Recipes

### 4.1 Files

A recipe is a folder, read from disk on every call and never seeded, exactly like a saved
view or topic plan:

```
<ARTMIND_HOME>/domains/preprocess/<name>/
    preprocess.yaml
    <step>.md            # one prompt file per LLM step
```

`paths.DOMAIN_PREPROCESS_DIR = ARTMIND_HOME / "domains" / "preprocess"`. The folder is part
of the vault's authoritative, committed files (`.artmind/domains/`).

Version guard, both halves: `preprocess save` refuses a draft that changes the saved recipe
without a higher `version`, and a downgrade (the saved-view rule), and stamps
`saved: {version, fingerprint}` into the stored `preprocess.yaml`; loading refuses a stored
recipe edited in place without a bump, or below its saved version (the topic-plan rule). The
fingerprint covers the definition (without `saved`) and every prompt file's bytes.

### 4.2 `preprocess.yaml`

```yaml
name: journal-voice-note
version: 1
description: Clean a spoken journal entry and shape it for the journal schema.
applies_to: [audio]            # source types: the file suffix without the dot (m4a, pdf), or `audio`
steps:
  - id: names                  # built-in, no prompt, no LLM
    kind: names
  - id: clean                  # in place: punctuation, fillers
    kind: llm
    mode: per_paragraph        # per_paragraph | whole
    prompt: clean.md
    check: {max_shrink: 0.25, keep_numbers: true}
  - id: structure              # restructure
    kind: llm
    mode: whole
    prompt: structure.md
    check: {keep_numbers: true, keep_capitalised: true}
```

`applies_to` and the schema binding (§4.3) take a source type as `source_type` records it
(`source.suffix.lstrip(".").lower()`, so `m4a`, `pdf`), or the group name `audio`, which
stands for every suffix in `audio_convert.AUDIO_SUFFIXES`. `kind` is `names` or `llm`; a later `code` kind is
reserved and rejected by validation until built.

### 4.3 Binding to a domain

A top-level key in the domain schema, read like `graph_extraction`:

```yaml
preprocess:
  audio: journal-voice-note    # source type -> recipe name
```

A domain without the key, or a source type not listed, is not preprocessed: existing vaults
are unchanged. A dotted child does **not** inherit it (same rule as `graph_extraction`).
`domains validate` errors when the recipe does not exist, does not list the source type in
`applies_to`, or fails its own validation, and warns on an unknown source type (JSON
`preprocess_bindings`). That check runs in `domains validate` only, never in `setup`, so a vault
pulled before its recipe folder still sets up; a malformed `preprocess:` key (not a map of
source type to name) is a schema error everywhere.

## 5. Name correction (`kind: names`)

Deterministic: no LLM, no new dependency (`difflib` is already used in `conflicts.py`,
`refine_graph.py`, `resolve_key.py`).

### 5.1 Inputs

1. **Learned corrections**, from the domain config (§5.4).
2. **Known names**: `named_classes(schema)` entities of the document's domain family, name
   and aliases, from one read query (`graph_query.read_session`, the same domain scope as
   `canonicalize.exact_name_hits`), each with `_observation_count`.
3. **The narrator** (`domain_config.narrator`) and any names listed in the step
   (`names: [...]`), so a vault with an empty graph has something to match.

If Neo4j cannot be reached, input 2 is empty: learned corrections still apply, no proposals
are made, and the record says so (§7).

### 5.2 Order of work

1. **Apply learned corrections.** Whole-word, case-folded replacement of each heard
   spelling by its canonical name; the replacement takes the first letter's case of the
   text it replaces. `Marlo` never rewrites `Marlowe`. Each replacement is recorded.
2. **Propose for the rest.** Candidate phrases are the 1–3 word capitalised phrases
   (`canonicalize.note_phrases`), minus sentence-initial common words, minus any phrase
   that already equals a known name or alias. Each is compared with every known name
   (the whole name, and for multi-word names the no-space form). A **proposal** is
   recorded when the best score is at least `PROPOSE_MIN_RATIO` (0.80, `difflib` ratio on
   case-folded text); the entity must have at least `PROPOSE_MIN_OBSERVATIONS` (2).
   A consonant-skeleton key (vowels and `h` dropped, `bh→b`, `dh→d`, `kh→k`, `ph→f`,
   `th→t`, `sh→s`, `w→v`, `z→s`, repeats collapsed) **ranks** proposals and lets a
   skeleton match with ratio ≥ 0.60 qualify; it never rewrites anything.
3. Up to `PROPOSE_CANDIDATES` (3) candidates are kept per phrase, best first.
4. **Nothing in the text changes for a proposal.**

Constants live at the top of `artmind/name_correction.py` and are tuned on real transcripts
(§11).

### 5.3 Why fuzzy matches are proposals only

Measured on a probe over real names from a private journal (run in `/tmp`; the names are
deliberately not reproduced here, and the tests use invented ones). With one entity close
to a new, *different* person's name, that person scored about 0.9 with no competitor and
would have been rewritten into the existing entity, and so did two more near-names (one at
0.87, one at 0.67 through the skeleton key). Adding near-name namesakes to the graph made
the genuinely correct corrections look ambiguous instead (best and runner-up within 0.02
to 0.11). Spelling cannot tell a
mis-hearing from another person, and no threshold fixes that; a human decision can. So a
fuzzy match is a proposal, an approval is a decision, and only decisions rewrite text.

### 5.4 Learning

Approved corrections are stored in the domain's plan config,
`<ARTMIND_HOME>/domains/plan/<domain>.yaml` (`domain_config.config_file`; a child domain
uses its parent's file, the most specific wins), beside `narrator`:

```yaml
name_corrections:
  PERSON:                 # entity class, as the domain schema spells it
    Marlo: Marlowe
    Jonn: John
```

Class keys are normalised the way the narrator's `entity_class` is (`_class_name`:
upper-cased, non-alphanumerics to `_`), which matches how schemas spell their classes
(`PERSON`). Validation warns on a class the domain's schema does not declare. The text
replacement itself is class-agnostic (a transcript carries no classes), so such a correction
still rewrites the text; the class is recorded with each correction.

Rejected spellings are kept in the same file, so they are not proposed again:

```yaml
name_rejections: [Teodor]
```

A spelling cannot be both approved and rejected; approving a rejected one withdraws the
rejection.

- The file is user data, never seeded, committed with the vault. Writing is atomic (temp
  file, `os.replace`), as `table_metadata` does; every other key survives.
- One heard spelling maps to one name. Validation (on read and on write) refuses a heard
  spelling that is already a canonical name, two classes mapping the same heard spelling to
  different names, and a canonical name that is itself a heard spelling. The message names
  the pair.
- It is not a graph write: no curation `Kind`, no `vault sync` change, no projection
  change. (A curation kind applies Cypher to the graph; this corrects text before
  extraction. The text is corrected before storage, so the misheard spelling never reaches
  an entity's `aliases`.)
- Reading uses `domain_config.config_file`, so `DomainConfigError` (unreadable file,
  malformed `name_corrections`) is the one error type; `narrator` parsing is unchanged.

## 6. LLM steps (`kind: llm`)

- **Modes.** `per_paragraph` sends each paragraph (blank-line separated, a leading
  `[HH:MM:SS]` kept out of the model's text and restored after) in its own call with the
  step prompt; a paragraph cannot be dropped wholesale. `whole` sends the document in one
  call. A `whole` step on a body over `PREPROCESS_WHOLE_MAX_CHARS` (24,000) is refused with
  a recorded fallback, not split silently.
- **Name candidates are context, never authority.** A step's prompt may carry the proposals
  (`{proposals}`) and known names (`{names}`); the model is told to keep a name as written
  unless context settles it. The model never writes `name_corrections`.
- **Cache.** `logs/preprocess-cache/<sha>.json`, one entry per call, keyed by recipe name and
  `version`, step id, the filled-in prompt (template, this call's text, the proposals and
  names shown) and model. A re-ingest of unchanged audio makes no call, and an approved
  correction re-runs only the paragraphs it changed.
  Private (it holds document text), never committed, never pruned by this stage.
- **Fidelity check** after each LLM step, against that step's input (`check:` keys):
  - `keep_numbers` — every distinct number in the input appears in the output (a merged
    repeat is not a loss).
  - `keep_capitalised` — every capitalised word in the input appears, case-folded and with a
    trailing possessive dropped, in the output, except words replaced by an applied
    correction, common words (`name_correction.COMMON_WORDS`) and spoken fillers ("Um",
    "Yeah"), which are capitalised only by position.
  - Both look past transcript scaffolding: `[HH:MM:SS]` stamps and `**speaker:**` labels.
    (Amended 2026-12-05: as first built, both checks failed every faithful summary of a
    transcript, so a `whole` summarising step always fell back to the raw text.)
  - `max_shrink` — output length is at least `1 - max_shrink` of the input's.
  In `per_paragraph` mode the check runs per paragraph: a failing paragraph keeps its input
  and the record counts `fell_back_paragraphs` (with the first `reason`); `fell_back: true`
  means nothing in the step was kept. In `whole` mode a failure keeps the step's input, with
  `fell_back` and a reason. A step never fails the ingest.
- **Provider.** The text goes to the configured provider, like the document summary; the
  `--dryRun` effect says so.

## 7. Record

`conversion.json` gains a `preprocess` block (`conversion` holds what converting did; this
holds what preprocessing did). It carries no document text.

```json
"preprocess": {
  "recipe": "journal-voice-note", "version": 1, "model": "…",
  "steps": [
    {"id": "names", "corrections": 2, "proposals": 1, "skipped": null},
    {"id": "clean", "calls": 7, "cached": 0, "fell_back": false},
    {"id": "structure", "calls": 1, "cached": 0, "fell_back": true, "reason": "numbers lost: 2"}
  ],
  "raw_sha256": "…"
}
```

Corrections and proposals themselves go in `<key>_chunks/preprocess.json` (offsets and
spellings, so they are private like the text): `corrections: [{from, to, class, at}]`,
`proposals: [{heard, candidates:[{name, class, score}], at:[…]}]`. `job-status` gains a
`preprocess` summary (counts and `fell_back` step ids), as it has `page_check`.

## 8. CLI

### 8.1 `artmind preprocess` (recipes and names)

| Command | Writes | Notes |
|---|---|---|
| `preprocess validate [NAME \| --path DRAFT]` | no | structure, version guard, prompt files, `applies_to`; all saved recipes when neither is given |
| `preprocess test (NAME \| --path DRAFT) --file PATH --domain D [--showText]` | cache only | runs the recipe on one converted source (its `raw.md`) or a `.md` file; prints raw vs prepared counts and the records; **sends the text to the provider**; `--dryRun` shows the steps and call count |
| `preprocess save --path DRAFT` / `delete NAME` | yes | atomic; version guard |
| `preprocess names list [--domain D]` | no | proposals recorded for documents of the domain, grouped by heard spelling with counts |
| `preprocess names approve HEARD --as NAME --class C --domain D` | yes | writes `name_corrections` |
| `preprocess names reject HEARD --domain D` | yes | `name_rejections`, so it is not proposed again |

`approve` / `reject` / `save` / `delete` are in `WRITE_COMMANDS` and have a tier-1
`--dryRun` with an `effect` block, and tests under `test/test_dry_run_<command>.py`.
`artmind-create-preprocess` (a skill under `artmind/skills/`) guides authoring, as
`artmind-create-view` does.

### 8.2 `artmind ingest preprocess`

`ingest preprocess [--domain D] [--match GLOB] [--stageOnly] [--dryRun]`: re-prepares
already-converted documents from their `raw.md` (or, per §3, the stored body of a document
never preprocessed) under the current recipe and corrections, rewrites the stored markdown,
and re-extracts those whose body changed (the version bumps, as for any content change), with
one projection rebuild at the end. An unchanged body is `unchanged`. A document whose domain
binds no recipe, or that lost its `raw.md` after preprocessing, is `skipped` with a reason.
Refuses while the ingest worker runs.
This is how an approved correction reaches earlier transcripts.

## 9. Review

Automatic with a check: ingestion runs the stage and extracts. Review is on request:
`preprocess test` shows raw vs prepared, `preprocess names list` shows what awaits a
decision, and `raw.md` is always beside the prepared text. A review gate that holds
extraction is out of scope.

## 10. Planning (`ingest sync --dryRun`)

`ingest_plan.plan_file` adds the recipe's LLM calls to a binary's `llm_calls`, and to
`ingest preprocess`'s plan. A source that still needs converting has no length yet (audio
has none until it is transcribed), so its count is an estimate, `estimated: true`: one call
per estimated chunk for each `per_paragraph` step and one for each `whole` step. A
document with a stored `raw.md` is counted exactly, from its paragraphs. The effect block's
`llm` count includes them, and its summary says the transcript goes to the configured
provider. A bound domain whose recipe is missing fails the plan with the validation
message.

## 11. Testing

All tests hermetic, synthetic names only. **No real recording, transcript, name or domain
from a private vault goes in `test/`, fixtures, docs or commits.**

- `name_correction`: whole-word and case handling, possessives, no rewrite of a longer
  word, sentence-initial stopwords, known names untouched, proposals only for ≥ threshold,
  namesake graphs (the §5.3 cases built from invented names assert *proposal, no rewrite*),
  no-space multi-word match, empty graph, Neo4j failure.
- `domain_config` additions: read/write `name_corrections`, parent inheritance, atomic
  write keeps other keys, conflict refusal, `DomainConfigError`.
- Recipe store: load, version guard (refuse change without bump, refuse downgrade),
  fingerprint, `applies_to`, `domains validate` errors and warnings.
- LLM steps with a fake client: per-paragraph isolation, timestamp preserved, whole-mode
  size refusal, cache hit makes no call, fidelity failure falls back and records.
- Pipeline: a mocked converter and fake graph through `_ingest_binary_derived` assert the
  body, `raw.md`, the `preprocess` block, that the version does not bump on an unchanged
  re-ingest, and that an unbound domain is byte-for-byte unchanged. A reextract test
  asserts no preprocessing and no call.
- `ingest preprocess`: re-prepares from `raw.md`, reports a missing one, bumps the version
  only if the body changed.
- Contract tests: new commands in the CLI tree, `WRITE_COMMANDS`, `--dryRun` tier-1 tests,
  `COMMAND_GROUPS` routing (`test_cli_guide`), plugin fixtures regenerated if a command's
  JSON changes.

**Not covered by tests, needs real data:** how many proposals a real recording yields, and
the thresholds in §5.2. They are measured on transcripts supplied outside the repo and
recorded here as numbers only.

## 12. Decisions and open points

Decided: a post-conversion stage on converted binaries; saved prompt recipes, not skills
or agents, run unattended; per-domain, per-source-type binding in the schema; raw text kept
beside the prepared text; deterministic name step with proposals only for fuzzy matches and
learning in the plan config; automatic with a fidelity check.

Open:

1. **Version bump on a recipe change.** `ingest preprocess` changes the body, so the
   version bumps like any content change. If a prompt tweak should not create a document
   version, `decide_version` needs a "same content, new preparation" tier. Not built here.
2. **Citing original wording.** A restructured body no longer has the speaker's words;
   `raw.md` is not searchable. Out of scope.
3. **Thresholds.** 0.80, 0.60, 2 observations and the 0.25 shrink are starting values.
4. **Whisper `initial_prompt` hints** (docling passes `InlineAsrMlxWhisperOptions
   .initial_prompt` through to `mlx_whisper.transcribe`): follow-up experiment.
5. **Staged `observations.json` as a name source** when Neo4j is down. Not in the first
   version.

## 13. Amendment (2026-12-05): note output, "path 3"

Status: **implemented** (2026-12-05); §13.11 lists what the build decided beyond this text.
Background and the three ingestion paths side by side:
[docs/ingestion-paths.md](../../ingestion-paths.md).

### 13.1 Why

As built (§3), a recipe's output is stored in `.artmind` as the document's body. That is
right when the binary is **the record** (a contract, a deck, a scan): the prepared text must
stay a faithful, uneditable copy of the source, and a recipe on it should only *repair* what
conversion broke (path 2). It is wrong when the binary is **raw material** for writing the
user owns (a voice memo, a whiteboard photo, workshop slides to be turned into notes): a
recipe that restructures produces new writing, and new writing belongs in the vault, where it
can be read and edited, not hidden in `.artmind`.

Path 3 writes the prepared text into the vault as a note. The note is then ingested by
path 1 like any note the user wrote; the binary itself never becomes a document.

### 13.2 Binding

The value of a `preprocess:` entry is either a recipe name (today's form, output `document`)
or a map:

```yaml
preprocess:
  pdf: contract-cleanup                  # path 2: output stays in .artmind
  pptx:
    recipe: workshop-notes
    output: note                         # path 3
    to: "{dir}/{stem}.md"                # optional; this is the default
```

- `output`: `document` (default) or `note`.
- `to`: the note's vault path, a template with `{dir}` (the binary's folder, vault-relative)
  and `{stem}` (its file stem). Only with `output: note`.
- `domains validate` errors on an unknown key or `output` value, on `to` without
  `output: note`, and on a `to` that does not end in `.md`; it warns when the rendered folder
  is not under a mapped path (the note would never be ingested) or is under `_Inbox/` or
  `_Topics/`.
- Read only through `schema_validate`; a dotted child does not inherit it (§4.3 unchanged).
  The choice is per domain and source type: a domain that needs some files of one type as
  records and others as raw material splits them into two folders mapped to two domains.

### 13.3 Trigger

None new. The user moves the binary from `_Inbox/` (never walked) into a mapped folder; the
ordinary ingest (`ingest pending`, `ingest async --pending`, the plugin, `ingest sync`) picks
it up. The folder's domain and the file's type choose the recipe through the binding; nothing
sniffs file content. `trigger: manual` in `vault.yaml` is unchanged.

### 13.4 The run

For a binary whose binding says `output: note`, `_ingest_binary_derived`:

1. Converts it exactly as path 2 does, under the binary's document key.
2. Keeps the raw text: `<key>_chunks/raw.md` (as §3).
3. Runs the recipe (§5-§6 unchanged: names, LLM steps, cache, fidelity checks).
4. Writes the note at the rendered `to` path (atomic write), with:

   ```markdown
   ---
   _source: 03. Work/Workshops/Workshop Q4.pptx      # vault-relative
   _source_sha256: …
   _recipe: workshop-notes@1
   _prepared_sha256: …                               # sha of the body as written
   ---
   ![[Workshop Q4.pptx]]

   <prepared text>
   ```

5. Records the outcome in `<key>_chunks/conversion.json`: `"output": "note"` and
   `"note": "<vault path>"`, beside the `conversion` and `preprocess` blocks (§7).
6. Does **not** version, register, chunk or extract the binary. The file result says
   `output: note`, `note: <path>` and `note_action`: `written | regenerated | unchanged |
   candidate | refused`.
7. The note is a vault-native markdown file in a mapped folder: it is ingested by path 1 in
   the same sync (it is added to the run's file list) or the next pending sync. Path 1 stamps
   `_artmind_id` and `_domain` into its frontmatter as for any note.

A later ingest of the same, unchanged binary whose note exists is a `no_op`.

### 13.5 Never append, never overwrite what is not ours

Path 3 always writes one note per binary. It never appends to, merges with or overwrites a
note it did not write: if the `to` path exists and its frontmatter `_source` is not this
binary, the binary's ingest is `skipped` with the reason and nothing is written. A different
`to` template is the fix (for example `"{dir}/{stem} voice.md"` next to daily notes of the
same stem).

### 13.6 Re-runs and edits

Three things can make a note out of date: the binary changed (new `source_sha256`), the
recipe changed (new version), or a name correction was approved. The first is noticed by the
ordinary ingest; the other two by `ingest preprocess` (§8.2), which covers path 3 too.

Whether the user edited the note is decided by hashing its **body** (everything after the
frontmatter, trailing whitespace normalised) and comparing with `_prepared_sha256`.
Frontmatter changes (the `_artmind_id`/`_domain` stamp, properties the user adds) are not
edits.

- **Unedited** -> regenerated in place: the body is rewritten and `_source_sha256`,
  `_recipe`, `_prepared_sha256` updated; every other frontmatter key, `_artmind_id`
  included, is kept. Path 1 then sees a changed body and re-extracts (the version bumps).
- **Edited** -> the note is not touched. The regenerated text is written to
  `_Inbox/<note stem> (regenerated).md`:

  ```markdown
  ---
  _regenerated_for: "[[03. Work/Workshops/Workshop Q4]]"
  _source: 03. Work/Workshops/Workshop Q4.pptx
  _source_sha256: …
  _recipe: workshop-notes@2
  ---
  <prepared text>
  ```

  and the note gets one frontmatter key, `_regenerated: "[[_Inbox/Workshop Q4 (regenerated)]]"`.
  That is a frontmatter-only change, so path 1 re-stamps without re-extracting. The user
  merges in Obsidian and deletes the candidate; the next ingest of the note sees the
  candidate gone and removes `_regenerated`. One candidate per note: a later regeneration
  overwrites its own candidate (recognised by `_regenerated_for`), never another file.

The candidate file is the report: no new `job-status` field. `_Inbox/` is never walked, but
a file named explicitly is ingested (`NEVER_WALKED`, not `NEVER_INGESTED`), so ingest also
**refuses any file whose frontmatter carries `_regenerated_for`**, even when named.

### 13.7 Switching a binding

A binary already ingested as a path-2 document whose binding changes to `output: note`: the
next `ingest preprocess` writes its note and retires the binary's document (the `docs retire`
path), so the graph never holds both. The reverse switch (note -> document) leaves the note,
which is the user's, and ingests the binary as a document again; the user deletes the note if
it is no longer wanted. Both are reported in the run's result.

### 13.8 What stays the same

Raw text, `preprocess.json` (proposals and corrections, so `preprocess names list` covers
path 3), the cache, the fidelity checks and the `preprocess` block in `conversion.json` are
all as in §3-§7, under the binary's key in `.artmind`. Path 2 (`output: document`) and
unbound domains are unchanged.

### 13.9 Testing (when built)

Hermetic, invented names: note written with the frontmatter above; binary not
versioned or extracted; second ingest `no_op`; refusal on a foreign file at `to`; unedited
regeneration keeps `_artmind_id`; edited note untouched, candidate written, `_regenerated`
set, then removed when the candidate is deleted; a named `_regenerated_for` file refused;
binding switch retires the document; `domains validate` checks of §13.2; an unbound domain
and a path-2 binding byte-for-byte unchanged.

### 13.10 Open points

1. **Dating the note.** A note is dated by its schema's rules for notes. A `to` template that
   adds a suffix (`{stem} voice.md`) may stop a filename pattern such as
   `^(\d{4}-\d{2}-\d{2})$` matching. Either the pattern allows a suffix, or the recipe
   writes the date as the note's first line (`first_line` patterns already exist). Decide
   per vault; `domains validate` could warn when a rendered sample name matches no pattern.
2. **Date placeholders in `to`** (`{yyyy}` from a dated stem) for year folders such as
   `Journal/Daily/{yyyy}/`. Not in the first version.
3. **Where the binary lives afterwards.** It stays where the user moved it; the note links to
   it. Moving binaries to an attachments folder is not done automatically.

### 13.11 Settled in the build

- **The binary must be in the vault.** A path-3 binary from outside the vault is `skipped`
  ("move it into a mapped folder"): the trigger is moving it there, and `{dir}` of an
  `_external_docs/` copy is never a mapped folder.
- **No unprepared notes.** A bound recipe that cannot be loaded writes no note; the binary's
  ingest `failed`s with the reason and is retried by the next ingest. (Path 2 keeps the raw
  text in that case; path 3 does not write raw text into the user's notes.)
- **Unchanged detection.** A path-3 binary is never staged, so `BinaryPlan.note_unchanged`
  (source sha recorded in `conversion.json`, the note present, not refused) is what makes a
  second ingest a `no_op` and keeps it out of `ingest pending`; a refusal is retried.
- **The markdown store holds no document** for a path-3 binary: the converter's copy is
  removed after conversion (it is kept as `raw.md`). After a binding switch, the retired
  document's markdown is removed too (its staging keeps it).
- **The note's domain** is the binary's: path 1 stamps it as `_domain`.
- **The binary's ingest result is the note's** (path 1's result, with `output`, `note`,
  `note_action`, `candidate`, `preprocess`, `binary`, and `filename` naming the binary), so
  `ingest sync`, the worker and `ingest_to_kg` extract the note with no change of their own.
- **`ingest preprocess`** covers path 3 (and the §13.7 switch, shown as `switch: document ->
  note` in its dry run); a re-run that meets an edited note is listed under `candidates`.
- **Pointer clean-up** runs whenever the note is ingested (and when its binary is), through
  the same guard in `ingest_file` that refuses a `_regenerated_for` candidate.
- Code: `artmind/preprocess/note_output.py` (writing, regenerating, candidates),
  `ingest._ingest_binary_to_note`, `schema_validate.PreprocessBinding`. Tests:
  `test/test_preprocess_note_output.py`, `test/test_ingest_path3.py`.
