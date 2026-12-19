# Ingestion paths: notes, converted binaries, and binaries that become notes

Status (2026-12-05): all three paths are built. Path 2's recipe stage is the preprocess stage
(spec [2026-12-05-preprocess-stage-design.md](superpowers/specs/2026-12-05-preprocess-stage-design.md)),
path 3 is its §13. Related: [vault.md](vault.md) (the
ownership rule, the ingest manifest, `_Inbox/`), [document-identity.md](document-identity.md)
(`_artmind_id`, versions).

Every example below uses invented files.

## The one question

What decides the path for a file is **what the file is to you**:

- **A note you wrote** is the document. artmind reads it as it is.
- **A binary that is the record** (a contract pdf, a slide deck you received, a scanned form)
  is the authority. The text artmind extracts from must be a faithful copy of it, so artmind
  keeps that text itself, out of your way, and only repairs what conversion broke.
- **A binary that is raw material** (a voice memo, a whiteboard photo, workshop slides you
  want turned into your own notes) is the start of writing you own. The prepared text is new
  writing, so it belongs in the vault as a note you can read and edit.

| | Path 1: note | Path 2: binary as the record | Path 3: binary to note |
|---|---|---|---|
| Source | `.md` in a mapped folder | pdf, pptx, docx, doc, html, image, audio in a mapped folder | same file types, in a mapped folder whose binding says `output: note` |
| What becomes the document | the note itself | converted (and optionally repaired) text in `.artmind` | a new note artmind writes into the vault |
| Who may edit the text | you | nobody (re-derived from the source) | you, after artmind writes it |
| Recipe allowed to | (no recipe) | repair only: names, broken lines, page furniture | clean up and restructure |
| Built | yes | yes | yes |

`vault.yaml` mappings decide whether a file is ingested and under which domain; the domain's
schema (`preprocess:`) decides between path 2 and path 3 per file type. `_Inbox/` is never
walked: dropping a file there does nothing, and moving it into a mapped folder is what says
"this is ready". No path adds an automatic trigger.

## Path 1: a note

A markdown file in a mapped folder is ingested from the file itself.

```
<vault>/
├── Journal/Daily/2026/2026-12-03.md                   ← the document; artmind stamps
│                                                         _artmind_id and _domain in frontmatter
└── .artmind/data/
    ├── documents/markdowns/<key>_chunks/…              ← chunk cache of the note
    └── kg/<domain>/<key>/…                             ← staging (observations, relationships, …)
```

Identity is `_artmind_id`, so renaming or moving the note keeps its history. Editing the body
makes a new version. No recipe ever runs on a note: it is your file under git, and artmind
keeps no derived copy of it. Images embedded in the note are described into the indexed text,
and the note itself is never rewritten.

## Path 2: a binary that is the record

The binary is converted (docling for pdf, pptx, docx and html; LibreOffice then the docx path
for a legacy `.doc`; the image model, never docling, for a standalone image; docling's
Whisper for audio). Unbound, the converted text is the document as it is. Bound to a recipe in the
domain schema (`preprocess: {pdf: contract-cleanup}`), the recipe repairs it first, and the
converter's own output is kept as `raw.md`.

Example: `Contracts/2026/Acme MSA.pdf`, domain `contracts`, bound to an imagined
`contract-cleanup` recipe (join words broken across lines, drop headers and footers inside
clauses, apply learned name corrections; strict checks, nothing reworded).

```
<vault>/
├── Contracts/2026/Acme MSA.pdf                         ← the source; never moved or changed
└── .artmind/
    ├── domains/
    │   ├── schemas/contracts_schema.yaml               ← preprocess: {pdf: contract-cleanup}
    │   ├── preprocess/contract-cleanup/                ← preprocess.yaml + one prompt per llm step
    │   └── plan/contracts.yaml                         ← name_corrections / name_rejections
    ├── data/
    │   ├── documents/markdowns/
    │   │   ├── Acme MSA~3f9c2a1b7d04.md                ← THE DOCUMENT: repaired text + _artmind_id, _domain
    │   │   ├── Acme MSA~3f9c2a1b7d04_artifacts/        ← images docling extracted + their descriptions
    │   │   └── Acme MSA~3f9c2a1b7d04_chunks/
    │   │       ├── raw.md                              ← converter output before the recipe (bound only)
    │   │       ├── preprocess.json                     ← corrections + name proposals, with offsets
    │   │       ├── conversion.json                     ← source sha/type/path, conversion + preprocess records
    │   │       ├── chunk_001.md …, chunks_meta.json    ← chunks of the repaired text
    │   └── kg/contracts/Acme MSA~3f9c2a1b7d04/         ← staging
    └── logs/preprocess-cache/<sha>.json                ← cached LLM answers (private, not committed)
```

- **Names.** The key is `<stem>~<12 hex of the source's vault path>`: two `Acme MSA.pdf` in
  different folders are two documents. A binary from outside the vault is first copied to
  `_external_docs/<12 hex of its original path>/`, and that copy is the source.
- **Dates.** Schema filename patterns match the source filename, not the keyed Markdown
  name. Use `artmind ingest retime --domain DOMAIN --document KEY --dryRun` to preview
  correcting an existing document without transcribing or extracting it again.
- **Versions.** The document is versioned on the (repaired) text: a version bumps only when it
  changes.
- **Re-running.** `--reextract` re-reads the stored text and never re-runs the recipe.
  `artmind ingest preprocess` re-runs it from `raw.md` (after a recipe change or an approved
  name correction).
- **Unbound** is the same tree without `raw.md` and `preprocess.json`: exactly how path 2
  worked before recipes existed.
- **Why repair only.** Chunk offsets, passages and citations point into the repaired text. A
  recipe that reworded a record would make the graph cite words the source never contained.

## Path 3: a binary that becomes your note

The binding says `output: note`. The binary is converted and prepared as in path 2, but the
prepared text is written into the vault as a note, and that note is ingested by path 1. The
binary itself is never a document.

Example: `Workshop Q4.pptx`, moved from `_Inbox/` into `03. Work/Workshops/`, domain `work`,
bound with `pptx: {recipe: workshop-notes, output: note}` (a recipe that turns slides into
decisions, actions and open questions).

```
<vault>/
├── 03. Work/Workshops/
│   ├── Workshop Q4.pptx                                ← the source; stays where you put it
│   └── Workshop Q4.md                                  ← THE DOCUMENT: written by artmind, then yours
│         frontmatter: _source, _source_sha256, _recipe, _prepared_sha256 (+ _artmind_id, _domain)
│         body: ![[Workshop Q4.pptx]] then the prepared text
├── _Inbox/Workshop Q4 (regenerated).md                 ← only when a re-run meets your edits
└── .artmind/data/documents/markdowns/
    └── Workshop Q4~<hex>_chunks/
        ├── raw.md                                      ← converter output
        ├── preprocess.json                             ← corrections + name proposals
        └── conversion.json                             ← … + "output": "note", "note": "<path>"
```

The run: convert, keep `raw.md`, run the recipe, write the note (default name `{stem}.md`
beside the binary, or the binding's `to` template), record it in `conversion.json`, then
ingest the note by path 1. The binary is not versioned, chunked or extracted.

**Rules**

- **One new note per binary.** Never appended to or merged with another note. If the target
  name holds a file this binary did not write (a daily note you typed beside `2026-12-03.m4a`),
  that file is left alone and the note is written beside it as `<stem>~1.md` (then `~2`, up to
  20), with `numbered_from` in the result. A re-run finds the numbered note again by its `_source`
  stamp and applies the usual rules to it. Fix it by hand, then merge or delete it. A `~N` name is
  not a date, so a date-pattern filename match (and the Daily Note Navbar) will not see it.
- **Your edits win.** artmind knows whether you edited the note by hashing its body against
  `_prepared_sha256` (frontmatter changes do not count).
  - The binary changed, the recipe changed, or a name correction was approved, and the note
    is **unedited**: the note is regenerated in place, `_artmind_id` kept, and path 1
    re-extracts it.
  - The note is **edited**: it is left alone. The regenerated text goes to
    `_Inbox/<note> (regenerated).md`, and the note gets a `_regenerated` link to it in its
    frontmatter. You merge in Obsidian and delete the candidate; the next ingest removes the
    link. The candidate in `_Inbox/` is the report; ingest refuses a candidate file even when
    named.
- **Switching** a binding from document to note retires the binary's old document when the
  note is written (`artmind ingest preprocess` does it for binaries already ingested), so the
  graph never holds both.
- **Archiving the note takes the binary too.** `docs archive` bundles and deletes the binary
  and its conversion folders with the note; left in its folder, the binary would have its note
  written again by the next ingest.
- **Only from inside the vault**, and **never unprepared**: a binary from outside the vault,
  or one whose recipe cannot be loaded, writes no note and says why.

## Choosing, and worked examples

- **Journal voice memos** (path 3). Bind `audio` with `output: note` in the journal domain.
  Watch the trap: a recording `2026-12-03.m4a` next to the daily note `2026-12-03.md` would
  collide on `{stem}.md`, and a `{stem} voice.md` template may no longer match a schema that
  dates notes by `^(\d{4}-\d{2}-\d{2})$`. Allow a suffix in the pattern, or have the recipe put
  the date on the note's first line.
- **Workshop slides into meeting notes** (path 3), as above.
- **Contracts, statements, reference pdfs** (path 2). Unbound if they convert cleanly; a
  repair-only recipe if conversion leaves broken lines or misread names.
- **The same file type both ways** (some decks are records, some raw material): put them in
  two folders mapped to two domains, each with its own binding. A dotted child domain does not
  inherit its parent's binding.

## Where to read more

- Preprocess recipes, the `names` step, LLM steps, records and CLI: the preprocess spec
  (§3-§10) and the `artmind-create-preprocess` skill.
- Path 3 in full: the preprocess spec, §13.
- Ownership of `.artmind/`, `_Inbox/`, mappings and triggers: [vault.md](vault.md).
