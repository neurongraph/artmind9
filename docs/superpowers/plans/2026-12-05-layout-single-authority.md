# Layout single authority

Goal: `VaultLayout` (`artmind/vault.py`) is the one place that knows where things
sit in a vault; `paths.py` derives from it; other modules ask one of the two.
Principle: relative structure lives behind the CLI seam, the root comes from the
vault marker/config. Audit: 2026-12-05 session.

## Done
- Steps 1-3 (same_as/data_model, source_links, paths.py derives from `VaultLayout`; `paths.py` builds `_RUN = VaultLayout(root, home=, data=)` so one layout serves vault, env override and bare `~/.artmind`). Step 3 also fixed `VaultLayout`'s stale `originals_dir`/`jobs_dir`/`snapshots_dir`/`chunks_dir` (nothing read them, but `init` created those dirs) and `init` now creates the real ones.

- Step 5: `Manifest.domain_for_path(path, vault_root)` is the one path->domain lookup (cli x2, worker); frontmatter / `--setDomain` precedence was already single-sourced in `ingest.ingest_file`, so only the lookup was duplicated.
- Step 4: `vault.RELATIVE` (layout rooted at ".") + `vault_ref()` give the vault-relative strings in `effect.records` / undo hints; 14 sites in 13 files moved; output strings unchanged.

## Done earlier (f5b44fe8)
- `provenance.py` uses `VaultLayout`; `VaultLayout.documents_dir/markdowns_dir` added.
- `test/test_layout_authority.py`: no `.artmind` literal in path joins outside
  `vault.py`/`paths.py`; `KNOWN` allowlist may only shrink.

## Steps (each its own commit, suite green)
1. **same_as / data_model.** `same_as.py:38` and `data_model.py:29-30` build
   `ARTMIND_HOME / "same_as.yaml"` / `data_model.yaml`. Add `VaultLayout.data_model`
   (same_as exists); route both through `paths` constants derived from the layout.
   8 other references to `SAME_AS_PATH`/`SAME_AS_FILE` keep working via the constant.
2. **source_links.py.** Replace `Path(".artmind/data/documents/markdowns")` with the
   layout's `markdowns_dir` made vault-relative; drop it from `KNOWN`.
3. **paths.py derives from the layout.** The ~40 `ARTMIND_HOME / "domains" / ...`
   joins become `_LAYOUT.<x>` where a vault exists, keeping the `~/.artmind`
   non-vault fallback. Add the missing layout properties (`topic_plans_dir`,
   `preprocess_dir`, `metadata_dir`, `mart_dir`, `insights_dir`, `plan_dir`,
   `table_mappings_dir`). Risk: import-time behaviour of `paths`; test both modes.
4. **Record-path helper.** The ~14 `effect.records` strings (`.artmind/data/kg/{d}`,
   `.../curation/...`) become `layout.record_path(...)`-style helpers so a layout
   change is one edit. Files: backfill, retime, ingest, ingest_plan, lifecycle,
   temporal, conflicts, synthesize, update, sameas, vault_sync, preprocess/reprepare.
5. **Domain resolution.** One `manifest.resolve_domain(rel, frontmatter, set_domain,
   fallback)` replacing the duplicated precedence in `cli.py` (`_mapped_domain`) and
   `worker.py` (`_domain_for`); test that both call paths agree.
6. **Injected root (optional, last).** Pass a `VaultLayout`/root into `ingest`
   instead of ~30 modules reading `ARTMIND_VAULT_DIR`; start with `ingest.py` (16
   refs). Only if multi-vault in-process use (admin-ui, tests) needs it.

Not audited: skills, the Obsidian plugin and wrapper scripts (check they don't
spell vault paths themselves before step 3 ships).
