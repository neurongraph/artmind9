---
name: artmind-create-preprocess
description: Creates and edits preprocess recipes for artmind -- saved steps (deterministic name correction, prompted clean-up or restructuring) that prepare a converted binary's text (audio transcripts, pdf, pptx, docx, images) before it is extracted, either kept in .artmind as the document or written into the vault as a note the user owns -- binds them to a domain, and runs the name-proposal review loop (approve or reject proposed spellings, then re-prepare earlier documents). Use for "clean up my voice notes before extraction", "fix misheard names in transcripts", "create a preprocess recipe", "review name proposals", or "apply this correction to old transcripts".
---

# artmind Preprocess Recipe Creator

A **recipe** prepares the text a converter produced (an audio transcript from hex, a docling
conversion) before artmind versions, chunks and extracts it. It lives with the domain's
files (`<ARTMIND_HOME>/domains/preprocess/<name>/`, committed with the vault) and a domain
schema binds it per source type. The converter's own output is kept beside the prepared
text as `<key>_chunks/raw.md`, so a changed recipe or an approved correction re-prepares
without converting again.

Read `references/recipe_format.md` before drafting: it is the full contract.

## Ground rules

- **Text leaves the machine.** Every `kind: llm` step sends the document's text to the
  configured provider (`ARTMIND_KG_LLM_PROVIDER` / `ARTMIND_KG_LLM_MODEL` in `config.env`).
  Always run `--dryRun` first and get the operator's explicit yes before a real
  `preprocess test` or `ingest preprocess`.
- **Only decisions rewrite names.** The `names` step rewrites a heard spelling only when a
  person approved it (`preprocess names approve`). A fuzzy match against the graph is a
  *proposal*: spelling cannot tell a mis-hearing from a different person. Never approve a
  proposal on the operator's behalf, and never write `name_corrections` by hand for them.
- **Put `names` first.** LLM steps then see corrected names, and the fidelity check judges
  them against corrected text.
- **Get explicit approval before `preprocess save`, `preprocess delete`, `names approve` and
  `names reject`.** None prompts. Show the `--dryRun` output and ask.
- **Bump `version` on any change.** A changed `preprocess.yaml` or prompt file without a
  higher `version` is refused on save and on load; a lower version is refused too.
- Drafts live in a plain temporary folder (`mktemp -d`, then `<tmp>/<recipe-name>/`), never
  in the recipes directory and never under `.artmind/data/`.
- Use invented names in any example you write into a prompt file; a recipe is committed.

## Flow A: create a recipe

1. Ask which domain and which source types (`audio`, or a suffix such as `pdf`), and what
   the text needs: names fixed, punctuation and fillers cleaned, or a restructure.
2. Draft `<tmp>/<name>/preprocess.yaml` and one prompt file per LLM step (format in the
   reference). Keep `check:` on every LLM step (`keep_numbers: true`, and
   `keep_capitalised: true` unless the step deliberately drops names).
3. `artmind preprocess validate --path <tmp>/<name> --compact`
4. Pick one converted document of the domain and dry-run:
   `artmind preprocess test --path <tmp>/<name> --file <source> --domain <d> --dryRun --compact`
   It reports paragraphs and the call count; it calls nothing.
   **If nothing of that type is converted yet** (the recordings are still in `_Inbox/`, and
   `preprocess test` answers "has not been converted yet"), do not convert one by hand and do
   not test on a different file: skip to steps 6-8 to save and bind the draft as version 1,
   then follow "Testing on the first file" below.
5. With the operator's yes: the same command without `--dryRun`, plus `--showText` to put
   raw and prepared text side by side. Read `record.steps`: a step with `fell_back: true`
   (or `fell_back_paragraphs`) failed its fidelity check and kept its input; tighten the
   prompt, not the check.
6. With the operator's yes: `artmind preprocess save --path <tmp>/<name> --dryRun`, then
   without `--dryRun`.
7. Bind it in the domain schema (top level; a dotted child does not inherit it):

   ```yaml
   preprocess:
     audio: <name>
   ```

   then `artmind domains validate --domain <d> --compact` (`preprocess_bindings` must be
   empty of errors).

   **Ask which output the operator wants** (`docs/ingestion-paths.md`):
   - **Document** (the short form above, path 2): the binary is the record (a contract, a
     statement, a received deck). The prepared text stays inside `.artmind` as the document,
     so the recipe must only repair (names, broken lines, page furniture), never reword.
   - **Note** (path 3): the binary is raw material for the operator's own writing (a voice
     memo, a whiteboard photo, slides to turn into meeting notes). The prepared text is
     written into the vault as a note they can read and edit, and the note is what gets
     extracted:

     ```yaml
     preprocess:
       audio:
         recipe: <name>
         output: note
         to: "{dir}/{stem}.md"     # optional; {dir} = the binary's folder, {stem} = its name
     ```

     If a note of that name already exists (a daily note `2026-12-03.md` beside a recording
     `2026-12-03.m4a`), path 3 never writes over it: the note goes beside it as
     `2026-12-03~1.md` (`~2`, ...) for the operator to fix by hand. A `~N` name does not match
     a `document_patterns` filename pattern like `^(\d{4}-\d{2}-\d{2})$`; allow `(?:~\d+)?` in
     the pattern, or have the recipe put the date on the first line. Another `to` such as
     `"{dir}/{stem} voice.md"` also works but hides the note from date-named tooling.
8. New conversions now use it. For documents already converted, go to Flow C. With
   `output: note`, the binary must be inside the vault, in a mapped folder: the operator
   moves it there from `_Inbox/`, and the next ingest writes and ingests the note.

## Testing on the first file (nothing converted yet)

`preprocess test` needs text that was already converted. When the domain has none, the
first real ingest is the test. Convert **one** file, then iterate on its kept raw text,
which costs one LLM call per round and no new transcription or extraction.

1. **Save and bind version 1** (Flow A steps 6-8), with `output: note` if the operator wants
   the result as a note. Check the dating trap of step 7 first.
2. **One file only.** Ask the operator to move a single file from `_Inbox/` into a mapped
   folder of the domain (or move it yourself after they name it and say yes). Keep the rest
   in `_Inbox/` until the recipe is right.
3. **Ingest it:** `artmind ingest sync "<vault path of the file>" --dryRun --compact`, show
   the call count, and after the operator's yes run it without `--dryRun`. Audio is
   transcribed on this machine; the recipe's LLM steps and the extraction send text to the
   configured provider. With `output: note` the result is a note beside the file (for
   example `2026-12-03 voice.md`); read it with the operator.
4. **Ask the operator not to edit that note while you iterate.** Once it is edited, later
   versions are written to `_Inbox/<note> (regenerated).md` instead of into the note.
5. **Find the kept raw text** (the converter's output, before the recipe):

   ```bash
   grep -l '"<vault path of the file>"' .artmind/data/documents/markdowns/*_chunks/conversion.json
   ```

   The `raw.md` in the same folder is the raw text.
6. **Iterate without ingesting.** Copy the saved recipe to a draft folder
   (`cp -R .artmind/domains/preprocess/<name> <tmp>/<name>`), change the prompt or steps,
   **bump `version`** (the draft is refused otherwise), and run
   `artmind preprocess test --path <tmp>/<name> --file <that raw.md> --domain <d> --showText --compact`
   (`--dryRun` first for the count). It treats the `.md` as raw text, writes nothing but
   the answer cache, and shows raw and prepared text side by side. Repeat until the operator
   is happy; check `record.steps` for `fell_back`.
7. **Apply it:** `artmind preprocess save --path <tmp>/<name>` (dry run first), then
   `artmind ingest preprocess --domain <d> --match "<vault path of the file>" --dryRun --compact`
   and, after the yes, without `--dryRun`. The unedited note is rewritten in place and
   extracted again, once.
8. **Then the rest:** the operator moves the remaining files into the mapped folder; the
   plugin's pending ingest (or `artmind ingest sync`) processes them with the final recipe.

## What path 3 leaves in the vault

- The note, beside the binary (or at `to`), starting with `![[<binary>]]`, with
  `_source`, `_source_sha256`, `_recipe` and `_prepared_sha256` in its frontmatter. It is the
  operator's note from then on.
- When the binary, the recipe or a name correction changes, an **unedited** note is
  regenerated in place. An **edited** note is never touched: the new text goes to
  `_Inbox/<note> (regenerated).md` and the note gets a `_regenerated` link to it. Tell the
  operator to merge what they want and delete the candidate; it is never ingested.
- The raw text, proposals and records stay in `.artmind`, under the binary's key, as for
  path 2.

## Flow B: review name proposals

1. `artmind preprocess names list --domain <d> --compact` -- spellings awaiting a decision,
   most documents first, with up to three candidates each.
2. For each row, ask the operator. Never decide from the score alone: a high score can be a
   different person with a similar name.
   - It is a mis-hearing:
     `artmind preprocess names approve "<heard>" --as "<name>" --class <CLASS> --domain <d> --dryRun`,
     then without `--dryRun` after the yes.
   - It is someone (or something) else:
     `artmind preprocess names reject "<heard>" --domain <d> --dryRun`, then without.
3. Corrections live in `<ARTMIND_HOME>/domains/plan/<d>.yaml` (`name_corrections`,
   `name_rejections`), beside `narrator`. A child domain uses its parent's file. Writing
   keeps every other key but drops YAML comments.

## Flow C: re-prepare documents already converted

`artmind ingest preprocess --domain <d> [--match "<glob>"] --dryRun --compact` lists the
documents, their recipe and an upper-bound call count. With the operator's yes, run it
without `--dryRun`: bodies that change are stored, re-extracted and get a new version;
unchanged ones are `unchanged`. A document converted before preprocessing existed uses its
stored text as raw text. One whose `raw.md` was deleted after preprocessing is `skipped`:
convert it again.

## Reading the record

- `<key>_chunks/conversion.json` `preprocess`: recipe, version, model, per-step counts,
  `fell_back` and `reason`. No text.
- `<key>_chunks/preprocess.json`: corrections and proposals with offsets (private).
- `artmind ingest job-status` shows a `preprocess` summary per file (counts and the ids of
  steps that fell back).
- `--reextract` re-reads the stored (prepared) markdown and never re-prepares.
