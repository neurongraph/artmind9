"""The preprocess stage (spec `docs/superpowers/specs/2026-12-05-preprocess-stage-design.md`):
saved recipes that prepare a converted binary's text before it is versioned and extracted.

`model` (recipe format), `store` (recipes on disk, version guard), `names_step` (deterministic
name correction), `llm_step` (prompted steps, cache, fidelity check), `run` (one recipe over one
text), `proposals` (`preprocess names list`).
"""
