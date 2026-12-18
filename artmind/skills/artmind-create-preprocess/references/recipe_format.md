# Preprocess recipe format

Spec: `docs/superpowers/specs/2026-12-05-preprocess-stage-design.md`. Code:
`artmind/preprocess/model.py` (parsing and version guard), `store.py`, `names_step.py`,
`llm_step.py`, `run.py`.

## Folder

```
<ARTMIND_HOME>/domains/preprocess/<name>/
    preprocess.yaml
    <step>.md          # one prompt file per LLM step
```

`<name>`: lowercase letters, digits and hyphens; it equals the folder name. `preprocess save`
copies `preprocess.yaml` and the prompt files the steps name; nothing else.

## `preprocess.yaml`

```yaml
name: voice-note
version: 1
description: Clean a spoken note and shape it for the journal schema.
applies_to: [audio]            # `audio` (every audio suffix) or lowercase suffixes: m4a, pdf
steps:
  - id: names                  # built-in, no LLM
    kind: names
    names: [Marlowe]           # optional: trusted spellings, matched even in an empty graph
  - id: clean
    kind: llm
    mode: per_paragraph        # per_paragraph | whole
    prompt: clean.md
    check: {max_shrink: 0.25, keep_numbers: true, keep_capitalised: true}
  - id: structure
    kind: llm
    mode: whole
    prompt: structure.md
    check: {keep_numbers: true}
```

| Key | Rule |
|---|---|
| `name` | required; equals the folder name |
| `version` | required positive integer; bump on any change to this file or a prompt |
| `description` | optional string |
| `applies_to` | required non-empty list; a schema binding must use a type listed here |
| `steps` | required non-empty list; ids unique, `[a-z0-9_-]` |
| `kind` | `names` or `llm` (`code` is reserved, refused until built) |
| `mode` | `llm` only: `per_paragraph` (one call per blank-line paragraph; in a transcript made before hex, a leading `[HH:MM:SS] ` stamp is held out and restored) or `whole` (one call; refused above 24,000 characters) |
| `prompt` | `llm` only: a `.md` file in the folder |
| `check` | `llm` only: `keep_numbers` (every distinct number of the input appears in the output; a spoken time "5 30" matches "5.30" or "5:30"), `keep_capitalised` (every capitalised word that could be a name appears, case-folded, possessive dropped; common words, fillers like "Um"/"Yeah", connectives that only open sentences ("Meanwhile", "Looks like"), words the text also writes in lowercase, and spellings the `names` step corrected are exempt; a name of 5+ letters the output respells closely, capitalised, is kept: a corrected mishearing), `max_shrink` (0-1: the output keeps at least `1 - max_shrink` of the input's length; leave it out for a summarising step). Both checks ignore `[HH:MM:SS]` stamps and `**speaker:**` labels (found only in transcripts made before hex, which are plain text), so a summary can pass them. |
| `saved` | written by `preprocess save` (`version`, `fingerprint`); do not edit |

A failed check, an empty answer or a provider error keeps that call's input: in
`per_paragraph` mode only that paragraph, recorded as `fell_back_paragraphs`; `fell_back`
is true when nothing in the step was kept. A step never fails the ingest.

## Prompt files

Placeholders, filled with plain text replacement:

- `{text}` -- the paragraph (`per_paragraph`) or the document (`whole`). Without it, the text
  is appended after the prompt.
- `{proposals}` -- the `names` step's proposals, one line each (`- Jonn: possibly John`).
- `{names}` -- known names the `names` step matched against.

Tell the model that proposals are context, not instructions: keep a name as written unless the
passage settles it. Ask for the text only, with no preamble.

## Binding (domain schema)

```yaml
preprocess:
  audio: voice-note    # source type -> recipe name; a suffix key beats `audio`
```

Not inherited by dotted children. `domains validate` errors on a missing or invalid recipe
and on a type the recipe's `applies_to` lacks; it warns on a type artmind does not ingest.

## Learned corrections (`<ARTMIND_HOME>/domains/plan/<domain>.yaml`)

```yaml
name_corrections:
  PERSON:              # class as the schema spells it
    Marlo: Marlowe
name_rejections: [Teodor]
```

One heard spelling maps to one name; a heard spelling cannot also be a canonical name, nor be
both approved and rejected. Written by `preprocess names approve|reject`.

## Caches and records

- `logs/preprocess-cache/<sha>.json`: one answer per call, keyed by recipe, version, step,
  the filled-in prompt and the model. Private, never committed, never pruned.
- `<key>_chunks/raw.md`, `<key>_chunks/preprocess.json`: committed with the vault; private
  like the document.
