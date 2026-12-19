# index-lite on its own (local) model

Date: 2026-12-19. Status: built (unmerged branch until committed).

## Problem

`artmind index-lite run` describes files outside the vault (bank statements, contracts, project
folders). Today every description, README block and image description goes through the vault's
one LLM switch, `ARTMIND_KG_LLM_PROVIDER` / `ARTMIND_KG_LLM_MODEL` / `ARTMIND_IMAGE_MODEL`. On a
machine whose extraction runs on a cloud provider (ibm_ica, openrouter), file samples from
anywhere on disk leave the machine. The only private option is `llm: off` per root
(name-only rows).

There is a second leak. `index.md` is ingested into the chunks-only `index` domain, and
`graph_extraction: false` skips every extraction call **but not the summary tree**: each chunk
of `index.md` (paths, file names, descriptions) goes to the main provider as a chunk-summary
call, plus one reduce.

## Decisions

### 1. index-lite has its own provider, text model and image model

Machine config (`~/.artmind/config.env`, `artmind/env.example`):

| Key | Unset means |
|---|---|
| `ARTMIND_INDEX_LLM_PROVIDER` | `ollama` \| `openrouter` \| `ibm_ica`. Unset: the vault's `ARTMIND_KG_LLM_PROVIDER`, and the three keys below are ignored (today's behaviour, unchanged). |
| `ARTMIND_INDEX_LLM_MODEL` | The provider's default text model (`resolve_llm_model`: `ministral-3:14b` for ollama). Never the extraction model: a cloud model id does not exist on ollama. |
| `ARTMIND_INDEX_LLM_URL` | ollama: `ARTMIND_KG_LLM_URL` when the vault provider is ollama too, else the ollama default `http://localhost:11434`. openrouter: its default endpoint. ibm_ica: its own base URL keys, as for extraction. |
| `ARTMIND_INDEX_IMAGE_PROVIDER` | `ARTMIND_INDEX_LLM_PROVIDER` (so one key makes text and images local), else the vault provider. |
| `ARTMIND_INDEX_IMAGE_MODEL` | Same provider as the vault's: `ARTMIND_IMAGE_MODEL`. ollama: `gemma4:e4b`. Any other provider that differs from the vault's: refused (no vision default exists). |
| `ARTMIND_INDEX_IMAGE_URL` | `ARTMIND_INDEX_LLM_URL` when the image provider is the text provider, else as for the text URL. |

Resolved once per run by `artmind/index_lite/models.py` (`resolve(env) -> Models`), which builds
the env each call is made with (the vault env with `ARTMIND_KG_LLM_PROVIDER` / `_URL` replaced)
and passes it to `extraction.call_llm(env=...)` / `extraction.describe_image(env)`. A bad
provider name or a refused image model fails the run up front (`ClickException`, exit 1)
naming the key, before any file is read.

**No fallback.** A failed call on the index provider is a failed call: the file is listed by
name (`CALL_FAILED`) and retried by the next run. It is never sent to the vault's provider.

The cache key already holds the model, so changing provider re-describes each file once.

### 2. The run says where content went

`index-lite run` and `index-lite status` JSON carry
`models: {text: {provider, model, local}, image: {provider, model, local}}` (`image` only when a
root has `images: on`). `local` is true only for ollama on a loopback host (`localhost`,
`127.0.0.1`, `::1`, unset URL) with a model that is not an Ollama cloud model (`-cloud` /
`:cloud` in the id). When a root with `llm: on` would send content to a non-local model, the run
adds one warning naming the provider. `effect.llm.model` is the text model, as before.

### 3. A schema can turn the summary tree off: `summaries: false`

A new boolean schema key, read only through `schema_validate.summaries_enabled(schema)` (own
schema; a dotted child does not inherit it, like `graph_extraction`). With it false:

- `extract_kg` makes no summary call and stages an empty `summaries.json`
  (`{"version", "disabled": true, "document": null, "chunks": []}`). The file is written, not
  omitted, because the staging swap carries old files over: an old `summaries.json` would
  otherwise be committed again. The commit then retires the document's old `DocSummary` nodes.
- `ingest summarise` skips the domain, `ingest sync --dryRun` counts no summary calls
  (`ingest_plan.llm_calls`), and `query survey` does not warn "summaries missing" for it.
- `domains validate` errors on a non-boolean.

The packaged `index` schema sets `summaries: false`: `vector-text` answers it, and the summary
legs of `survey` add nothing for one-line rows. **Vaults keep their own schema copy**, so an
existing vault gets it only through `artmind init --force --schema index` inside the vault,
followed by `artmind ingest sync Index --reextract` to retire the summaries already made.

With both changes, an index root on a local model sends nothing off the machine: descriptions
and images use the index provider, chunks of `index.md` get no LLM call, and embeddings are
already local (`ARTMIND_KG_EMBEDDINGS_PROVIDER=ollama`).

## Out of scope

- **The baseline skill.** It runs in the user's own coding agent, whose model reads the
  project; artmind does not choose it. To keep that local, run the agent on a local model
  (opencode with an `ollama/...` model). Harvested `_baseline/` notes are then ingested like any
  note, so extraction goes to the vault's provider. A per-domain provider override would fix
  that; it is a general change to extraction and is not built here.
- A per-root provider in `index_lite.yaml`. One machine-wide switch covers the case; add a root
  key later if someone needs two.
- Image description during ingestion (`ARTMIND_IMAGE_MODEL` with the vault provider) is
  unchanged.
