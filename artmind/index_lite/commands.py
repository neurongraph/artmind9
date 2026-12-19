"""The `artmind index-lite run|status` logic, kept out of `cli.py` (spec §3, plan T7)."""

from __future__ import annotations

from pathlib import Path

from artmind.index_lite import config as cfg
from artmind.index_lite import convert, run
from artmind.index_lite.describe import DEFAULT_SAMPLE_CHARS, Describer, sample_chars
from artmind.index_lite.sidecar import load
from artmind.index_lite.walk import walk_files
from artmind.vault import VaultLayout


def other_vault_roots(own_vault: Path | None) -> tuple[dict[str, list[cfg.RootConfig]], list[str]]:
    """Each other registered vault's roots (spec §3: a root is indexed by one vault), and
    warnings for configs that could not be read. Only registered vaults are compared."""
    from artmind import vault_registry as vr

    out: dict[str, list[cfg.RootConfig]] = {}
    warnings: list[str] = []
    own = own_vault.resolve() if own_vault is not None else None
    for entry in vr.load():
        try:
            if own is not None and entry.vault.resolve() == own:
                continue
        except OSError:
            continue
        path = VaultLayout(entry.vault).artmind_dir / cfg.CONFIG_NAME
        try:
            roots = cfg.load_roots(path)
        except cfg.ConfigError as exc:
            warnings.append(f"the vault {entry.name!r} has an unreadable {cfg.CONFIG_NAME}: {exc}")
            continue
        if roots:
            out[entry.name] = roots
    return out, warnings


def select(roots: list[cfg.RootConfig], names: tuple[str, ...]) -> list[cfg.RootConfig]:
    if not names:
        return roots
    known = {r.name: r for r in roots}
    missing = [n for n in names if n not in known]
    if missing:
        listed = ", ".join(sorted(known)) or "none are configured"
        raise cfg.ConfigError(f"no root named {', '.join(missing)} in {cfg.config_path()} ({listed})")
    return [known[n] for n in names]


def _uses_extra(root: cfg.RootConfig, files) -> bool:
    if not root.llm or root.mode == "readme":
        return False
    return convert.needs_ingest_extra({convert.kind_of(f.rel, images=root.images) for f in files})


def needs_ingest_extra(roots: list[cfg.RootConfig]) -> bool:
    """A configured `files`/`project` root has files only docling or openpyxl can read."""
    for root in roots:
        if root.path.is_dir() and _uses_extra(root, walk_files(root.path, root.ignore).files):
            return True
    return False


def run_roots(roots: list[cfg.RootConfig], vault: Path, *, dry_run: bool, rebuild: bool,
              max_files: int | None, harvest_notes: bool, retry_failed: bool = False) -> dict:
    describer = Describer(model="dry-run") if dry_run else Describer()
    results, skipped, warnings = [], [], []
    for root in roots:
        if not root.path.is_dir():
            skipped.append({"root": root.name, "reason": f"{root.path} is not on this machine"})
            warnings.append(f"{root.name}: {root.path} is not on this machine; skipped")
            continue
        result = run.run_root(root, vault, dry_run=dry_run, rebuild=rebuild, max_files=max_files,
                              harvest_notes=harvest_notes, describer=describer, retry_failed=retry_failed)
        results.append(result)
        warnings += result.warnings
    return {"results": results, "skipped": skipped, "warnings": warnings,
            "model": None if dry_run else (describer._model if describer.calls or describer.cache_hits else None)}


def effect_for(results: list[run.RootResult], *, dry_run: bool, model: str | None, harvest_notes: bool):
    from artmind.cli_conventions import Change, Effect
    from artmind.topics.shape import estimate_cost

    indexes = [r.index for r in results]
    readmes = [f"{r.root}:{e['folder']} ({e['action']})" for r in results for e in r.readmes]
    notes = [f"{h['source']} -> {h['dest']}" for r in results for h in r.harvest if h["action"] != "refused"]
    calls = sum(r.llm_calls for r in results)
    changes = [Change("index_write", len(indexes), indexes)]
    if readmes:
        changes.append(Change("readme_regenerate", len(readmes), readmes))
    if harvest_notes and notes:
        changes.append(Change("harvest_note", len(notes), notes))
    described = sum(r.changed + r.new for r in results)
    summary = (f"Index {len(results)} root(s): {described} changed or new file(s) or folder(s), "
               f"{calls} LLM call(s){' at most' if dry_run else ''}")
    if readmes:
        summary += f", {len(readmes)} README block(s)"
    if notes:
        summary += f", {len(notes)} baseline note(s) into the vault"
    sample = sample_chars() if dry_run else DEFAULT_SAMPLE_CHARS
    return Effect(
        summary=summary,
        changes=changes,
        llm_calls=calls,
        llm_model=model,
        est_cost_usd=estimate_cost([sample] * calls, 0) if calls else None,
        reversible=False,
        undo=None,
        travels=True,   # index.md, the sidecar and harvested notes are vault files, committed
        records=[str(Path(i).parent / "index.sidecar.yaml") for i in indexes],
    )


def status_of(roots: list[cfg.RootConfig], vault: Path) -> list[dict]:
    from artmind.index_lite import harvest
    from artmind.index_lite.sidecar import classify

    rows = []
    for root in roots:
        index_md, sidecar_path = run.index_paths(vault, root.name)
        side = load(sidecar_path)
        row = {"root": root.name, "mode": root.mode, "path": str(root.path), "on_this_machine": root.path.is_dir(),
               "llm": root.llm, "images": root.images, "index": str(index_md.relative_to(vault)),
               "generated_at": side.generated_at, "indexed": len(side.files) if root.mode != "project" else len(side.readmes)}
        if root.path.is_dir() and root.mode != "readme":
            walked = walk_files(root.path, root.ignore)
            found = classify(walked.files, side, sha_of=None)
            row.update(changed=len(found.changed), new=len(found.new), gone=len(found.gone),
                       failed=sum(1 for r in side.files.values() if r.source == "failed"),
                       vaults_skipped=walked.vaults_skipped)
            if root.mode == "project":
                row["pending_harvest"] = len(harvest.plan(root.path, walked.files, vault, side.harvest, dry_run=True).pending)
        rows.append(row)
    return rows
