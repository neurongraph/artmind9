---
name: artmind-create-preprocess
description: Creates and edits preprocess recipes for artmind -- saved steps (deterministic name correction, prompted clean-up or restructuring) that prepare a converted binary's text (audio transcripts, pdf, pptx, docx, images) before it is versioned and extracted -- binds them to a domain, and runs the name-proposal review loop (approve or reject proposed spellings, then re-prepare earlier documents). Use for "clean up my voice notes before extraction", "fix misheard names in transcripts", "create a preprocess recipe", "review name proposals", or "apply this correction to old transcripts".
---

# artmind Preprocess Recipe Creator

A **recipe** prepares the text a converter produced (a Whisper transcript, a docling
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
8. New conversions now use it. For documents already converted, go to Flow C.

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
