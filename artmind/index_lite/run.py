"""One root, end to end (spec §5-§9): classify, describe, render, write, harvest.

The dry run is a stat walk only: no hashing, no conversion, no LLM call, no write (R7). Its
plan counts every file whose mtime or size moved as changed (a real run may find some of
them merely touched) and estimates one LLM call per changed, describable file.
"""

from __future__ import annotations

import hashlib
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from artmind.index_lite import convert, harvest, readme, render
from artmind.index_lite import sidecar as sc
from artmind.index_lite.config import RootConfig
from artmind.index_lite.describe import Describer, readme_block, sample_chars
from artmind.index_lite.walk import Walk, find_readme_folders, folder_of, project_folders, sha256_file, walk_files

INDEX_DIR = "Index"
#: Per changed project folder, the files sampled for its README block.
PROJECT_SAMPLE_FILES = 8


@dataclass
class RootResult:
    root: str
    mode: str
    path: str
    index: str                       # vault-relative index.md
    files: int = 0                   # files (or project folders) in the index
    unchanged: int = 0
    touched: int = 0
    changed: int = 0
    new: int = 0
    gone: int = 0
    described: int = 0
    name_only: int = 0
    deferred: int = 0
    conversions: int = 0
    llm_calls: int = 0
    image_calls: int = 0
    cache_hits: int = 0
    vaults_skipped: list[str] = field(default_factory=list)
    readmes: list[dict] = field(default_factory=list)
    harvest: list[dict] = field(default_factory=list)
    written: bool = False
    warnings: list[str] = field(default_factory=list)

    def to_json(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if k != "warnings"}


def index_paths(vault: Path, name: str) -> tuple[Path, Path]:
    folder = vault / INDEX_DIR / name
    return folder / sc.INDEX_NAME, folder / sc.SIDECAR_NAME


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _describable(rel: str, root: RootConfig) -> bool:
    return root.llm and convert.kind_of(rel, images=root.images) != "none"


def _name_only(stat, why: str, sha: str | None = None) -> sc.FileRecord:
    return sc.FileRecord(stat.rel, stat.mtime, stat.size, sha, None, "name-only", why)


def _progress(root: RootConfig, n: int, total: int, rel: str, step: str, started: float) -> None:
    """One `index-lite:` line on stderr per file read, so a slow or stuck run can be told apart
    (stdout keeps only the JSON). `step`: what the file took (`cache`, `text`, `docling`, ...)."""
    print(f"index-lite: {root.name} {n}/{total} {rel} ({step}, {time.monotonic() - started:.1f}s)",
          file=sys.stderr, flush=True)


def _step_of(rel: str, root: RootConfig, record: sc.FileRecord, cached: bool) -> str:
    if cached:
        return "cache"
    if record.why and "docling took longer" in record.why:
        return "docling timeout"
    kind = convert.kind_of(rel, images=root.images)
    if not record.description:
        return "name-only"
    return "converted+llm" if kind == "convert" else f"{kind}+llm"


def _describe_file(root: RootConfig, stat, sha: str, describer: Describer, tmp: Path, limit: int,
                   result: RootResult) -> sc.FileRecord:
    if not root.llm:
        return _name_only(stat, "`llm: off` for this root", sha)
    kind = convert.kind_of(stat.rel, images=root.images)
    if kind == "none":
        return _name_only(stat, convert.name_only_reason(stat.rel, images=root.images), sha)
    hit = describer.cached(sha) if kind != "image" else None
    if hit is not None:
        return sc.FileRecord(stat.rel, stat.mtime, stat.size, sha, hit, "llm")
    got = convert.text_for(root.path / stat.rel, stat.rel, tmp, limit=limit, images=root.images,
                           describe_image=describer.describe_image if root.images else None)
    result.conversions += int(got.converted)
    if got.timed_out:
        result.warnings.append(f"{root.name}: {stat.rel}: {got.why}")
    if got.text is None:
        return _name_only(stat, got.why or "nothing to describe", sha)
    if kind == "image":
        return sc.FileRecord(stat.rel, stat.mtime, stat.size, sha, got.text, "llm")
    folder = str(Path(stat.rel).parent)
    description = describer.describe(content_sha=sha, name=Path(stat.rel).name, folder=folder, sample=got.text)
    if description is None:
        result.warnings.append(f"{root.name}: {stat.rel}: the description call failed; listed by name")
        return _name_only(stat, sc.CALL_FAILED, sha)
    return sc.FileRecord(stat.rel, stat.mtime, stat.size, sha, description, "llm")


def _classify(root: RootConfig, walked: Walk, side: sc.Sidecar, *, dry_run: bool, rebuild: bool) -> sc.Classified:
    base = sc.Sidecar() if rebuild else side
    return sc.classify(walked.files, base, sha_of=None if dry_run else (lambda rel: sha256_file(root.path / rel)))


def _cap(to_read: list, root: RootConfig, max_files: int | None, describable) -> tuple[list, list]:
    """(described now, deferred): name-only files never count against the cap."""
    limit = max_files if max_files is not None else root.max_files
    now, later, used = [], [], 0
    for stat in to_read:
        if describable(stat.rel):
            if used >= limit:
                later.append(stat)
                continue
            used += 1
        now.append(stat)
    return now, later


# ── files ────────────────────────────────────────────────────────────────────


def _run_files(root: RootConfig, vault: Path, *, dry_run: bool, rebuild: bool, max_files: int | None,
               describer: Describer, result: RootResult, side: sc.Sidecar, walked: Walk) -> sc.Sidecar | None:
    found = _classify(root, walked, side, dry_run=dry_run, rebuild=rebuild)
    result.unchanged, result.touched = len(found.unchanged), len(found.touched)
    result.changed, result.new, result.gone = len(found.changed), len(found.new), len(found.gone)
    now, later = _cap(found.to_read, root, max_files, lambda rel: _describable(rel, root))
    result.deferred = len(later)
    if dry_run:
        result.llm_calls = sum(1 for s in now if _describable(s.rel, root))
        result.files = len(walked.files) - len(later)
        return None
    records = {r.path: r for r in found.unchanged + found.touched}
    for stat in later:   # deferred: keep the old row (or none) so the next run picks it up
        old = side.files.get(stat.rel)
        if old is not None and not rebuild:
            records[stat.rel] = old
    limit = sample_chars()
    with convert.temp_dir() as tmp:
        for n, stat in enumerate(now, 1):
            started, hits = time.monotonic(), describer.cache_hits
            sha = found.shas.get(stat.rel) or sha256_file(root.path / stat.rel)
            rec = _describe_file(root, stat, sha, describer, tmp, limit, result)
            records[stat.rel] = rec
            _progress(root, n, len(now), stat.rel, _step_of(stat.rel, root, rec, describer.cache_hits > hits), started)
    result.described = sum(1 for r in records.values() if r.description)
    result.name_only = sum(1 for r in records.values() if not r.description)
    result.files = len(records)
    return sc.Sidecar(root.name, root.mode, None, dict(sorted(records.items())), {}, dict(side.harvest))


# ── readme ───────────────────────────────────────────────────────────────────


def _readme_sources(folder_path: Path) -> list[Path]:
    """The files a readme-mode row is read from: README.md, then each manifest present."""
    return [p for p in (folder_path / n for n in (readme.README_NAME, *readme.MANIFESTS)) if p.is_file()]


def _readme_row(folder: str, sources: list[Path]) -> tuple[str | None, str, str | None]:
    """(description, source, why) for one project folder, first found: prose in its README's
    intro (before the first `##` section); its manifest's `description` (marked with where it
    came from); prose anywhere in the README; else a name-only reason."""
    readme_path = next((p for p in sources if p.name == readme.README_NAME), None)
    text = readme_path.read_bytes().decode("utf-8", errors="replace") if readme_path is not None else ""
    intro = readme.excerpt(text, intro_only=True) if text else None
    if intro:
        return intro, "readme", None
    for path in sources:
        if path.name in readme.MANIFESTS:
            described = readme.manifest_description(path.name, path.read_bytes())
            if described:
                return f"{described} _(from {path.name})_", "manifest", None
    anywhere = readme.excerpt(text) if text else None
    if anywhere:
        return anywhere, "readme", None
    if readme_path is None:
        return None, "name-only", "no README.md"
    if not text.strip():
        return None, "name-only", "README.md is empty"
    return None, "name-only", "the README holds no prose"


def _run_readme(root: RootConfig, vault: Path, *, dry_run: bool, rebuild: bool, result: RootResult,
                side: sc.Sidecar) -> sc.Sidecar | None:
    """One row per project folder. The change check covers the README and the manifests
    together: `mtime` is the newest of them, `size` their sum, `sha256` over all of them."""
    folders, skipped = find_readme_folders(root.path, root.depth, root.ignore)
    result.vaults_skipped = skipped
    stats = []
    for folder in folders:
        sources = _readme_sources(root.path / folder)
        st = [p.stat() for p in sources]
        stats.append((folder, max((int(x.st_mtime) for x in st), default=0), sum(x.st_size for x in st), sources))
    records: dict[str, sc.FileRecord] = {}
    for folder, mtime, size, sources in stats:
        old = None if rebuild else side.files.get(folder)
        if not sources:
            records[folder] = sc.FileRecord(folder, 0, 0, None, None, "name-only", "no README.md")
            continue
        if old is not None and old.mtime == mtime and old.size == size:
            records[folder] = old
            result.unchanged += 1
            continue
        if dry_run:
            result.changed += 1
            continue
        digest = hashlib.sha256()
        for path in sources:
            digest.update(path.name.encode() + b"\0" + path.read_bytes() + b"\0")
        sha = digest.hexdigest()
        if old is not None and old.sha256 == sha:
            records[folder] = sc.FileRecord(folder, mtime, size, sha, old.description, old.source, old.why)
            result.touched += 1
            continue
        result.changed += 1
        text, source, why = _readme_row(folder, sources)
        records[folder] = sc.FileRecord(folder, mtime, size, sha, text, source, why)
    result.gone = len(set(side.files) - {f for f, *_ in stats})
    result.files = len(stats)
    if dry_run:
        return None
    result.described = sum(1 for r in records.values() if r.description)
    result.name_only = len(records) - result.described
    return sc.Sidecar(root.name, root.mode, None, dict(sorted(records.items())), {}, {})


def excerpt_or_none(raw: bytes) -> str | None:
    return readme.excerpt(raw.decode("utf-8", errors="replace"))


# ── project ──────────────────────────────────────────────────────────────────


def _readme_rels(folder: str) -> set[str]:
    base = "" if folder == "." else f"{folder}/"
    return {f"{base}{readme.README_NAME}", f"{base}{readme.CANDIDATE_NAME}"}


def _run_project(root: RootConfig, vault: Path, *, dry_run: bool, rebuild: bool, describer: Describer,
                 result: RootResult, side: sc.Sidecar, walked: Walk) -> tuple[sc.Sidecar | None, list]:
    """Returns the new sidecar (None on a dry run) and the index's folder entries."""
    own = set().union(*(_readme_rels(f) for f in project_folders(walked))) if walked.files else set()
    files = [f for f in walked.files if f.rel not in own]   # our README writes are not changes
    found = _classify(root, Walk(files, walked.vaults_skipped), side, dry_run=dry_run, rebuild=rebuild)
    result.unchanged, result.touched = len(found.unchanged), len(found.touched)
    result.changed, result.new, result.gone = len(found.changed), len(found.new), len(found.gone)
    changed_folders = sorted({folder_of(s.rel) for s in found.to_read} | {folder_of(r.path) for r in found.gone})
    folders = sorted({folder_of(f.rel) for f in files})
    newest = {f: max((s.mtime for s in files if folder_of(s.rel) == f), default=None) for f in folders}
    result.files = len(folders)
    if dry_run:
        for folder in changed_folders:
            if folder not in folders:
                continue
            path = root.path / ("" if folder == "." else folder) / readme.README_NAME
            action = readme.plan_action(path, (side.readmes.get(folder) or {}).get("block_sha256"))
            result.readmes.append({"folder": folder, "action": action})
            result.llm_calls += int(root.llm)
        return None, [(f, (side.readmes.get(f) or {}).get("summary"), newest[f]) for f in folders]

    records = {r.path: r for r in found.unchanged + found.touched}
    readmes = {f: dict(v) for f, v in side.readmes.items() if f in folders}
    limit = sample_chars()
    per_file = max(500, limit // PROJECT_SAMPLE_FILES)
    with convert.temp_dir() as tmp:
        for folder in changed_folders:
            if folder not in folders:
                readmes.pop(folder, None)
                continue
            changed_here = [s for s in found.to_read if folder_of(s.rel) == folder]
            samples = []
            for stat in changed_here:
                sha = found.shas.get(stat.rel) or sha256_file(root.path / stat.rel)
                records[stat.rel] = sc.FileRecord(stat.rel, stat.mtime, stat.size, sha, None, "folder")
                if root.llm and len(samples) < PROJECT_SAMPLE_FILES:
                    started = time.monotonic()
                    got = convert.text_for(root.path / stat.rel, stat.rel, tmp, limit=per_file, images=root.images,
                                           describe_image=describer.describe_image if root.images else None)
                    result.conversions += int(got.converted)
                    if got.timed_out:
                        result.warnings.append(f"{root.name}: {stat.rel}: {got.why}")
                    if got.text:
                        samples.append((stat.rel, got.text))
                    step = "docling timeout" if got.timed_out else ("sampled" if got.text else "no text")
                    _progress(root, len(samples), PROJECT_SAMPLE_FILES, stat.rel, step, started)
            for rec in found.gone:
                records.pop(rec.path, None)
            if not root.llm:
                continue
            folder_path = root.path if folder == "." else root.path / folder
            readme_path = folder_path / readme.README_NAME
            current = None
            if readme_path.exists():
                _, current, _ = readme.parse_sections(readme_path.read_text(encoding="utf-8", errors="replace"))
            parts = (hashlib.sha256(repr(samples).encode()).hexdigest(), readme.block_sha(current or ""))
            started = time.monotonic()
            block = readme_block(describer.model, readme.prompt_for(folder, current, samples), parts, describer)
            _progress(root, changed_folders.index(folder) + 1, len(changed_folders), f"{folder}/{readme.README_NAME}",
                      "README llm" if block is not None else "README call failed", started)
            if block is None:
                result.warnings.append(f"{root.name}: {folder}: the README call failed; its block is unchanged")
                continue
            outcome = readme.write_readme(folder_path, folder, root.name, block,
                                          (readmes.get(folder) or {}).get("block_sha256"))
            entry = {"folder": folder, "action": outcome.action}
            if outcome.candidate:
                entry["candidate"] = outcome.candidate
                result.warnings.append(f"{root.name}: {outcome.reason}")
            result.readmes.append(entry)
            readmes[folder] = {"path": outcome.readme, "block_sha256": outcome.block_sha256,
                               "summary": readme.summary_of(block)}
        for stat in found.to_read:
            records.setdefault(stat.rel, sc.FileRecord(stat.rel, stat.mtime, stat.size,
                                                       found.shas.get(stat.rel), None, "folder"))
    for rec in found.gone:
        records.pop(rec.path, None)
    # Our own README writes moved these files; re-stat them so they never read as changes.
    entries = [(f, (readmes.get(f) or {}).get("summary"), newest[f]) for f in folders]
    result.described = sum(1 for _, s, _ in entries if s)
    result.name_only = len(entries) - result.described
    return sc.Sidecar(root.name, root.mode, None, dict(sorted(records.items())), readmes, dict(side.harvest)), entries


# ── the root ─────────────────────────────────────────────────────────────────


def run_root(root: RootConfig, vault: Path, *, dry_run: bool = False, rebuild: bool = False,
             max_files: int | None = None, harvest_notes: bool = True,
             describer: Describer | None = None) -> RootResult:
    describer = describer or Describer()
    index_md, sidecar_path = index_paths(vault, root.name)
    result = RootResult(root.name, root.mode, str(root.path), str(index_md.relative_to(vault)))
    side = sc.load(sidecar_path)
    calls_before, images_before, hits_before = describer.calls, describer.image_calls, describer.cache_hits
    walked = walk_files(root.path, root.ignore) if root.mode != "readme" else Walk([], [])
    result.vaults_skipped = list(walked.vaults_skipped)
    entries = None
    if root.mode == "files":
        new_side = _run_files(root, vault, dry_run=dry_run, rebuild=rebuild, max_files=max_files,
                              describer=describer, result=result, side=side, walked=walked)
    elif root.mode == "readme":
        new_side = _run_readme(root, vault, dry_run=dry_run, rebuild=rebuild, result=result, side=side)
    else:
        new_side, entries = _run_project(root, vault, dry_run=dry_run, rebuild=rebuild, describer=describer,
                                         result=result, side=side, walked=walked)
    if result.vaults_skipped:
        result.warnings.append(f"{root.name}: skipped {len(result.vaults_skipped)} vault folder(s) inside the root: "
                               f"{', '.join(result.vaults_skipped[:5])}")
    if result.deferred:
        result.warnings.append(f"{root.name}: {result.deferred} more file(s) deferred past the cap; re-run to continue")

    harvest_plan = None
    if root.mode == "project" and harvest_notes:
        harvest_plan = harvest.plan(root.path, walked.files, vault, side.harvest, dry_run=dry_run)
        result.warnings += [f"{root.name}: {w}" for w in harvest_plan.warnings]
        result.harvest = [{"source": i.source, "target": i.target, "action": i.action, "dest": i.dest}
                          for i in harvest_plan.items if i.action != "skip"]

    if dry_run:
        return result

    result.llm_calls = describer.calls - calls_before
    result.image_calls = describer.image_calls - images_before
    result.cache_hits = describer.cache_hits - hits_before
    assert new_side is not None
    new_side.generated_at = _now()
    if root.mode == "files":
        text = render.render_files(root.name, str(root.path), new_side.generated_at, list(new_side.files.values()))
    elif root.mode == "readme":
        text = render.render_readme(root.name, str(root.path), new_side.generated_at, list(new_side.files.values()))
    else:
        text = render.render_project(root.name, str(root.path), new_side.generated_at, entries or [])
    if harvest_plan is not None:
        harvest.apply(root.path, vault, harvest_plan, new_side.harvest)
    if root.mode == "project":
        _restat_readmes(root, new_side)
    # index.md first, then the sidecar: a crash leaves a stale sidecar (the next run re-reads)
    # rather than a sidecar claiming an index that was never written.
    sc.atomic_write_text(index_md, text)
    sc.save(sidecar_path, new_side)
    result.written = True
    return result


def _restat_readmes(root: RootConfig, side: sc.Sidecar) -> None:
    """Drop README rows from the file records: they are ours, tracked under `readmes`."""
    for rel in [r for r in side.files if r.rsplit("/", 1)[-1] in (readme.README_NAME, readme.CANDIDATE_NAME)]:
        side.files.pop(rel, None)
