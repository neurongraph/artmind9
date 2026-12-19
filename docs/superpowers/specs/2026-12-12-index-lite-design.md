# index_lite: folder indexes without a vault

Date: 2026-12-12. Status: **implemented 2026-12-13** (plan `docs/superpowers/plans/2026-12-12-index-lite.md`, amendments A1–A9); live check 2026-12-13 on three files/readme roots and a project-root copy: the second run made no LLM call and no conversion; pdfs are read from their text layer, docling only for scans.

Answers the user's index_lite ask (2026-12-12): many working and personal folders need only a
name, path, mtime and description to be searchable — not full knowledge extraction. User
decisions 2026-12-12, per root mode: personal/official roots (**files**) get per-file
descriptions read from the files' content, with docling conversions kept **temp and
discarded**; coding projects (**readme**) only read their existing READMEs and write nothing;
projects_work roots (**project**) additionally get a generated per-folder README that the index
then summarises. The index (and its mtime sidecar) lives in **any vault that needs access to
it**, in a **chunks-only domain**. Sibling designs: `2026-12-12-federated-vault-query-design.md`
(the surfaces these indexes are searched from) and `2026-12-12-work-baseline-flow-design.md`
(the baseline notes this spec's harvest step routes, §9). Review against the code
2026-12-13: user decision — image content is **off by default, opt-in per root** (`images:
on`, §5); plus a vault-inside-a-root ignore (§3, §5) and how tables are sampled (§5).

## 0. In one paragraph

Not every folder deserves a vault. `index-lite` is a new top-level command that walks
**configured roots** outside the vault — a documents folder, a projects tree, a Box/OneDrive
work folder — and writes, per root, two files into the vault: `Index/<slug>/index.md`, the
human- and agent-readable rendering (filename, path, mtime, description) that is ingested like
any note into a chunks-only domain, and `Index/<slug>/index.sidecar.yaml`, the machine-readable
snapshot of every file's path, mtime, size and content sha that makes re-runs cheap: mtime and
size equal means unchanged and nothing is read; a changed mtime with an equal sha is a
cloud-sync touch, not a change. Content is read only for changed files: docling converts
binaries to markdown under a temp folder in `logs/` that is deleted after the run, a bounded
sample goes to the configured provider for a one-line description, and the answer is cached by
content sha so a re-run never re-pays. The three modes differ in what they read and write:
**files** writes nothing in the source tree, **readme** reads existing READMEs only, and
**project** generates a README per project folder under a sha-guarded marker block that never
clobbers a user edit. `run` is a tier-1 dry-run write command: the plan comes from a stat walk
alone — no content reads, no LLM — and harvests stamped baseline notes (§9) on the same run.

## 1. Facts this design rests on (checked 2026-12-12)

| Fact | Where checked |
|---|---|
| Chunks-only domains exist: `graph_extraction: false` makes `extract_kg` skip every LLM graph step, stage chunks + embeddings with empty observations, and route `artmind-query` straight to `vector-text` | spec 2026-10-30; `artmind/ingest.py` |
| docling converts pdf/pptx via subprocess, docx, html (`.html/.htm`, `html_convert.convert_html`; merged from origin/master 2026-12-13) and audio in-process; it lives in the `[ingest]` extra, and `ingest.SUPPORTED_SUFFIXES` already names what is convertible | `artmind/docling_render.py`; `docs/INSTALL.md` |
| Content-keyed LLM caches that are never pruned are an established pattern: `logs/backfill-cache/<sha>.json`, `logs/preprocess-cache/`, `logs/topic-map-cache/` | `backfill.py`; preprocess spec 2026-12-05 |
| Regenerate-in-place with a sha guard, a `(regenerated)` candidate in `_Inbox`, `_regenerated_for` frontmatter, and a candidate that is never ingested even when named | `artmind/preprocess/note_output.py`; spec 2026-12-05 §13 |
| Bounded content sampling before an LLM call is an established pattern (`ARTMIND_KG_SUMMARY_SAMPLE_CHARS`, default 12000) | `artmind/document_context.py` |
| `vault.yaml` mappings decide ingestion; an unmapped path is never ingested; `_Inbox` and `_Topics` are never walked | `artmind/manifest.py`; `ingest.py:112-160` |
| Cloud-sync folders (Box/OneDrive) can re-touch files without changing content | user report 2026-12-12 — the sha check (§4) is the defence |

Consequence: every mechanism this design needs already exists as a pattern somewhere in
artmind; the new work is composition. The one genuinely new decision is the mode split, and
that is the user's, not the code's.

## 2. Requirements

| # | Requirement |
|---|---|
| R1 | Three modes, explicit per root: `files`, `readme`, `project` — never auto-detected |
| R2 | Incremental by mtime+size first, content sha second: an unchanged file is never read; a re-touched but unchanged file costs a read, not an LLM call |
| R3 | docling conversions are temp files under `logs/`, deleted after the run, on success and on failure |
| R4 | The mtime list is a machine-readable **sidecar** next to `index.md`; `index.md` is the rendering |
| R5 | Configuration is per vault (`<ARTMIND_HOME>/index_lite.yaml`): any vault that needs access to an index can hold it |
| R6 | index files reach the graph only through a normal `vault.yaml` mapping into a chunks-only domain; `index-lite` itself never commits to the graph |
| R7 | `run` is a tier-1 dry-run write command: plan from a stat walk, no content reads, no LLM, effect block with an LLM cost estimate |
| R8 | Cost is capped and cached: descriptions are one LLM call per changed file, cached by content sha, bounded by `--maxFiles` per root per run with the remainder deferred, never lost |
| R9 | (Amended 2026-12-19: index-lite may have its own provider and models, `ARTMIND_INDEX_*`; spec `2026-12-19-index-lite-local-model-design.md`.) **Content samples go to the configured provider** (like every artmind LLM step); `llm: off` per root is the escape hatch that falls back to name-only descriptions. **Images never leave the machine unless the root says `images: on`** (decision 2026-12-13): conversion runs with image description off and `ARTMIND_PAGE_REPAIR` forced to `detect` |
| R10 | `files` and `readme` roots are never written to; `project` roots are written only under the README marker block (§7), which never clobbers a user edit |

## 3. Roots and configuration

`<ARTMIND_HOME>/index_lite.yaml`, committed with the vault (machine-independent except paths;
`~` expands per machine — a machine that lacks a root gets a warning and skips it, an honest
absence, not an error):

```yaml
roots:
  - name: documents            # unique slug; becomes Index/<name>/
    path: ~/Documents/official
    mode: files
  - name: projects
    path: ~/projects
    mode: readme
    depth: 2                   # how deep to look for project folders (default 3)
  - name: work_projects
    path: ~/Documents/work     # Box/OneDrive-synced
    mode: project
    llm: on                    # default; off = name-only descriptions
    images: off                # default; on = embedded images and image files described too (§5)
    ignore: ["~$*", "*.tmp"]   # added to the mode's default ignores
```

Commands: `artmind index-lite run [--root NAME] [--dryRun] [--rebuild] [--noHarvest]` and
`artmind index-lite status [--root NAME]` (config + last-run freshness, changed-file counts,
pending harvests). `status` is the config validator: unknown keys, a bad mode, a duplicate
name or a path that is inside a vault are `ClickException`s (exit 1); `images: on` with
`llm: off` is refused as contradictory. The reverse — a vault *inside* a root — is not an
error: the walk skips every directory holding `.artmind/vault.yaml` (and its whole subtree),
counted in `warnings`, so `~/Documents` never sweeps a vault's notes, `.artmind/data` or
staging into an index (checked 2026-12-13: nothing in the design stopped it). A root that appears in
another vault's `index_lite.yaml` is also refused, **naming the other vault** (decision
2026-12-12; checked against the machine vault registry, registry spec §9 — one root, one
harvesting vault, no split-brain records). `--rebuild` ignores the
sidecar and re-describes everything (the caches still hold). `run` with no `--root` runs every
configured root.

## 4. The sidecar

`Index/<slug>/index.sidecar.yaml`, beside its `index.md`, committed with the vault (it
documents what the index covers):

```yaml
root: work_projects
mode: project
generated_at: 2026-12-12T09:00:00Z
files:
  - path: clientA/slides/final.pptx   # relative to the root
    mtime: 1765000000
    size: 48213
    sha256: …                  # written the first time the file is read
readmes:                       # project mode only (§7)
  - path: clientA/README.md
    block_sha256: …
harvest:                       # §9; records of routed baseline notes
  - source: clientA/_baseline/suppliers.md
    sha256: …
    target: Research/clientA/suppliers.md
    harvested_at: …
```

The change check is two-step (R2): mtime and size equal to the sidecar → unchanged, nothing is
read. mtime or size differs → read the file and hash it; an equal sha updates the sidecar's
mtime and keeps the description (the cloud-sync touch case); a different sha is a real change.
`sha256` is absent only for files never read (name-only rows, §5).

## 5. Mode `files`: per-file descriptions

For personal/official roots — bank statements, licenses, health records, correspondence — on
cloud or local disk, outside any vault.

- **Walk** with the mode's default ignores (`.git`, `node_modules`, `.venv`, `__pycache__`,
  `.DS_Store`, `~$*` office locks, `.tmp*` sync temporaries, `.#*`, and any directory that is
  a vault — §3) plus per-root `ignore`.
- **Changed or new file** → by suffix (checked against `ingest.py` 2026-12-13):
  - pdf / pptx / docx / html (`DOCLING_SUFFIXES`) → docling into
    `logs/index-lite-tmp/<run-id>/`, deleted in `finally` (R3), with image description
    **off** and `ARTMIND_PAGE_REPAIR` forced to `detect` for the run (R9), so no image leaves
    the machine; html through `html_convert.convert_html` (decision 2026-12-13), which never
    fetches or describes images (an `<img>` becomes its alt text), so `images: on` does not
    change an html file;
  - csv / xlsx / xlsm (`STRUCTURED_EXTENSIONS`) → no docling and no structured store: per
    sheet, the sheet name, header row and first rows as text (openpyxl, read-only, already
    in the `[ingest]` extra), within the sample bound — the description says what the table
    holds, not its numbers;
  - text / code suffixes → read directly;
  - audio → name-only (ASR is too heavy for an index);
  - image files (`IMAGE_EXTENSIONS`) and unknown binaries → name-only, unless `images: on`;
  - every name-only row counted in `warnings`, never silent.
- **`images: on`** (per root, default off; decision 2026-12-13): embedded images in pdf /
  pptx / docx (not html, above) are described through `ARTMIND_IMAGE_MODEL` as in ingestion
  (`ingest._describe_images`, page repair still off), and image files get one description
  call each; descriptions cached by image sha beside the text cache. The privacy line then
  names images too: **image content of these files goes to the configured image model**.
- **Describe:** a bounded sample (default 4,000 chars, `ARTMIND_INDEX_SAMPLE_CHARS`) → one
  LLM call (the extraction model, `resolve_llm_model(load_env())`) → a description of at most
  200 characters. Prompt versioned as `INDEX_DESC_PROMPT_VERSION = 1`. Answers cached at
  `logs/index-lite-cache/<sha>.json`, never pruned (R8) — the same contract as the backfill
  cache.
- **Caps:** `--maxFiles` (default 100 changed files per root per run; decision 2026-12-12);
  the remainder is deferred with a warning and a `next` that **names the count** ("37 more
  files deferred — re-run to continue" — incrementality picks up where it stopped, and the
  number says whether a re-run is worth it).
- **`llm: off`:** descriptions are name-only. The spec states the privacy fact as loudly as
  the preprocess spec does (R9): **file content of personal documents goes to the configured
  provider in this mode** (text only, unless `images: on`); the most sensitive roots should
  run with `llm: off`, and the skill / docs say so. Filenames, paths, mtimes and descriptions end up in `index.md`, committed
  with the vault's private repo, like every other vault note.
- **Writes nothing in the source tree** (R10).

index.md rows (grouped by subfolder):

```markdown
## Bank/Statements
| File | Modified | What it is |
|---|---|---|
| statement-2026-03.pdf | 2026-03-31 | HDFC savings account quarterly statement, March 2026 |
```

## 6. Mode `readme`: read, never write

For coding projects — GitHub repos, not on cloud.

- A **project folder** is any directory up to `depth` (default 3) whose direct child
  `README.md`, `pyproject.toml` or `package.json` exists (manifests added 2026-12-13). Repo internals below a project folder are not walked: the README is the
  project's own summary, and re-describing `src/` would repeat it.
- The description, first found (decision 2026-12-13, after the live check): a prose block in
  the README's intro, before its first `##` section; the `description` of its `pyproject.toml`
  (`[project]`) or `package.json`, marked `_(from <file>)_` (uv's "Add your description here"
  placeholder ignored); a prose block anywhere in the README. Prose is plain text: headings,
  fenced code, HTML blocks, tables, lists and figure captions are skipped; markdown and inline
  HTML are stripped; a block under 40 characters gives way to a longer one; bounded at 600
  characters. The row's date is the newest of those files' mtimes. An empty README is named as
  such. Nothing else is read; **nothing is
  written** (R10) — the generated-file naming question that haunted README.md never arises.
- Incremental on the README's and manifests' mtime+sha together, same sidecar rules (§4). A folder without a
  README gets a name-only row, so the index stays complete over the tree.
- README facts only (decision 2026-12-12): the row records path, excerpt and README mtime;
  the repo's git remote and last-commit date are **not** recorded.

## 7. Mode `project`: a generated README per folder

For projects_work roots — slides and Excels on Box/OneDrive. Everything in `files` (walk,
sidecar, changed-file sampling) **plus** folder-level READMEs instead of per-file
descriptions:

- **Project folders** are the root's direct children that contain files, plus the root itself.
- A folder with **any** mtime change → (1) sample the changed files (text directly;
  pptx/xlsx/pdf/html via temp conversion; `_baseline/` notes are **included** — decision
  2026-12-12: they are content, and a README that reflects the research is the point),
  (2) one LLM call regenerates the folder's
  README **marker block** — input: the current block plus the samples; output at most ~100
  lines, first section `## Summary` — and (3) the folder's index entry **is** that `##
  Summary`. No mtime changes → no LLM call, no README write, no index change (the user's
  "if there are no changes in mtime, no need to regenerate readme or index desc").
- **README write rules** (R10), reusing the `note_output` pattern:
  - no README → create one, frontmatter `_index_lite: {root, block_sha256}` plus the marker
    block;
  - README without markers → insert the block after the frontmatter, touch nothing else;
  - marker block unchanged since our last write (recorded `block_sha256` matches) →
    regenerate in place;
  - **user-edited marker block** (sha differs) → never clobber: write
    `README (regenerated).md` beside it and a `_regenerated` pointer in the original's
    frontmatter, with a `warnings` line — the user merges by hand.
- Everything outside the marker block — including the baseline agent's `## Deliverable`
  section (baseline spec §4) — is never touched.

The marker block:

```markdown
<!-- artmind:index-lite begin -->
## Summary
…
## Contents
…
<!-- artmind:index-lite end -->
```

Marker syntax is HTML comments (decision 2026-12-12): they survive round trips through more
editors than a frontmatter-declared section list and stay invisible when rendered.

## 8. index.md: rendering and ingestion

- One document per root at `<vault>/Index/<slug>/index.md`, frontmatter (title, root path,
  mode, `generated_at`). Body by mode: `files` — subfolder sections with `File | Modified |
  What it is` tables; `readme` — one row per project folder (path, README date, excerpt);
  `project` — one `##` section per folder with its `## Summary` and a pointer to the README's
  path on disk.
- Ingestion is the normal pipeline's (R6): the user maps `Index/**` to a domain in
  `vault.yaml`; a new default schema `index_schema.yaml` (seeded like the others, only when
  absent) declares `graph_extraction: false` and a chunking-friendly prompt. Version bumps,
  supersession and vault-sync fingerprints behave exactly as for any note.
- Chunk-summary cost is **accepted in v1** (decision 2026-12-12): index documents build
  DocSummary trees like any chunks-only document, but summaries are cached by chunk sha, so
  the cost is paid on change, not per run. Measure; add a schema knob only if index domains
  come to dominate summary spend.
- `index-lite` never commits to the graph. It writes vault files; `ingest sync` / `vault sync`
  pick them up through the mapping.

## 9. Harvest: baseline notes into the vault

Bridge to `2026-12-12-work-baseline-flow-design.md` (which defines the stamps and the skill).
Mechanics only, here — deterministic, no LLM (R1 there):

- Walk `project` roots for `*.md` carrying `_baseline_for` frontmatter.
- **No target file in the vault** → copy to `_Inbox/<stem>.md`. The drafting area's semantics
  are untouched: moving the note out of `_Inbox` is what marks it ready.
- **Target exists and its body sha equals the sha recorded at the last harvest** (unedited
  since) → update in place.
- **Target edited since** → `_Inbox/<stem> (regenerated).md` with `_regenerated_for`, a
  pointer on the target, and the candidate-never-ingested guard — `note_output`'s helpers
  reused as-is.
- The sidecar's `harvest` list records each routed note; a re-harvest triggers only on a
  changed source sha. `run` harvests by default (`--noHarvest` skips); the dry run lists every
  planned copy as `changes[{kind: harvest_note, …}]`; `status` reports pending notes.

## 10. What changes where

| Change | Files | Size |
|---|---|---|
| index_lite module: walk/ignore, sidecar, describe (docling temp + sha cache), readme generation + marker guard, render, harvest | new `artmind/index_lite/` | large |
| CLI: `index-lite run\|status` (tier-1 dry run, effect with LLM estimate), `WRITE_COMMANDS` | `cli.py`, `cli_conventions.py` | medium |
| Seeded chunks-only `index_schema.yaml` | `artmind/domains/schemas/` | small |
| Obsidian plugin command "Index folders": runs `artmind index-lite run --compact` (one command, every configured root — decision 2026-12-12; incremental + capped makes running all cheap). The plugin parses no config: roots live in `index_lite.yaml`, not `vault.yaml`, and the CLI reads its own config — discovery stays where it belongs. Amends the plugin spec 2026-09-30 | `obsidian/artmind-obsidian/src/` | small |
| Docs: root-mode guidance in the ingestion-helper skill | `artmind/skills/artmind-ingestion-helper/` | small |
| Tests: hermetic walk/sidecar/cache/marker/harvest with a stubbed provider and stubbed docling; dry run asserts no LLM call and no writes; a nested vault is skipped; with `images` off no image-model call is made and page repair stays `detect`; xlsx sampling sends headers and first rows only | `test/test_index_lite*.py`, `test/_dry_run.py` | large |

Live check on this machine: one `files` root with a few pdfs/statements, one `readme` root
with two real repos, one `project` root with a slides folder — re-run twice, assert the second
run makes zero LLM calls (cache + mtime) and zero conversions.

## 11. Rejected alternatives

| Alternative | Why not |
|---|---|
| Keep the converted markdown permanently (data-dir archive) | User decision 2026-12-12: temp and discarded. The graph never needed it, and privacy wants fewer copies of statements and licenses on disk |
| Per-file descriptions in `project` mode | User decision 2026-12-12: the folder README is generated first and the index summarises the README — one LLM call per changed folder, not per file |
| Auto-detect modes (git repo → readme, …) | A wrong guess silently file-lists a repo; the mode is a deliberate per-root decision (user decision: named roots in config) |
| Write anything into `files` roots | Personal/official trees stay byte-identical; the vault is the only thing that changes |
| docling in `readme` mode | The README already says what the project is; reading `src/` repeats it at real cost |
| One global Index.md for all roots | One document per root keeps ingestion, versioning, diffs and `--root` re-runs independent |
| Harvest straight into mapped vault folders | Bypasses the `_Inbox` review contract; the user files notes, not the command |
| Graph extraction over the indexes | The searchable unit is a description row; chunks-only is the fitted tool (spec 2026-10-30), and it keeps the graph free of thousands of file entities |

## 12. Open for the spec

Settled in review 2026-12-12 and folded into the body: `--maxFiles` stays 100 and the
deferral `next` names the remaining count (§5); the README marker block is delimited by
HTML comments (§7); `readme` mode records README facts only, no git remote or last-commit
date (§6); chunk-summary cost is accepted in v1 (§8); a root in two vaults' configs is
refused at validation, naming the other vault (§3); the Obsidian plugin gets one "Index
folders" command over all roots (§10). Still open, both **measure, then freeze**:

1. Ignore-list defaults per mode — measure on the real roots before freezing them.
2. How often the sha check saves an LLM call on Box/OneDrive roots (if the mtime fast
   path is rarely wrong, it stays anyway — it is free).
