"""Parts of a document (spec 2026-12-10 §6.5, §7.3): candidates from the structure tree, one
classification call per section batch, names and keys by code, titled-list members. Pure modules:
no I/O, no LLM; a part's text is read from the body by its span, never stored."""
