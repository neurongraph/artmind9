"""index_lite: folder indexes without a vault (spec docs/superpowers/specs/2026-12-12-index-lite-design.md).

`artmind index-lite run|status` walks the roots configured in `<ARTMIND_HOME>/index_lite.yaml`
and writes, per root, `Index/<name>/index.md` (the rendering, ingested like any note into a
chunks-only domain) and `Index/<name>/index.sidecar.yaml` (the mtime/size/sha snapshot that
makes re-runs cheap) into the vault.

Modules: `config` (roots, validation), `walk` (stat walk, ignores, nested-vault skip),
`sidecar` (the snapshot and the change check), `convert` (temp conversions, deleted after
the run), `describe` (bounded sample, one cached LLM call per changed file), `readme`
(project-mode README marker block), `harvest` (baseline notes into `_Inbox`), `render`
(index.md), `run` (one root end to end).

File content samples go to index-lite's own model (`models`: `ARTMIND_INDEX_LLM_*` /
`ARTMIND_INDEX_IMAGE_*`, else the vault's provider; `llm: off` per root sends nothing); image
content only with `images: on`. Caches and temp conversions are private and
live under the run folder's `logs/`.
"""
