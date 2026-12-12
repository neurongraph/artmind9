"""`vault sync`: git-diff-driven, CDC-style replay (spec
docs/superpowers/specs/2026-09-25-vault-sync-design.md)."""
import re
import subprocess
from pathlib import Path

import pytest

import artmind.vault_sync as vs


def _init_git_repo(path):
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=path, check=True)


def _commit_all(path, message):
    subprocess.run(["git", "add", "-A"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-qm", message], cwd=path, check=True)


@pytest.fixture()
def repo(tmp_path):
    _init_git_repo(tmp_path)
    return tmp_path


@pytest.fixture(autouse=True)
def _no_worker(tmp_path, monkeypatch):
    import paths
    monkeypatch.setattr(paths, "WORKER_PID_FILE", tmp_path / "worker.pid")


VAULT_ID = "vault-under-test"


class _FakeGraphState:
    """The graph side of `artmind.sync_state`, in memory: what one Neo4j
    holds between runs. Two `sync()` calls sharing one instance model two
    runs against the same graph -- or two machines sharing one AuraDB."""

    def __init__(self):
        self.bookmarks: dict[str, str] = {}
        self.fingerprints: dict[str, str | None] = {}
        self.fingerprint_reads: list[list[str]] = []
        self.bookmark_writes: list[tuple[str, str]] = []

    def read_graph_bookmark(self, vault_id, *, timeout=None):
        return self.bookmarks.get(vault_id)

    def write_graph_bookmark(self, vault_id, commit):
        self.bookmark_writes.append((vault_id, commit))
        self.bookmarks[vault_id] = commit

    def read_document_fingerprints(self, doc_ids, *, timeout=None):
        self.fingerprint_reads.append(sorted(set(doc_ids)))
        return {d: self.fingerprints[d] for d in doc_ids if d in self.fingerprints}


@pytest.fixture(autouse=True)
def graph(tmp_path, monkeypatch):
    """Every test's vault has a `vault_id`, and its graph bookmark and
    fingerprints live in a `_FakeGraphState` rather than Neo4j."""
    from artmind import sync_state

    (tmp_path / ".artmind").mkdir(exist_ok=True)
    (tmp_path / ".artmind" / "vault.yaml").write_text(f'vault_id: "{VAULT_ID}"\n')
    fake = _FakeGraphState()
    monkeypatch.setattr(sync_state, "read_graph_bookmark", fake.read_graph_bookmark)
    monkeypatch.setattr(sync_state, "write_graph_bookmark", fake.write_graph_bookmark)
    monkeypatch.setattr(sync_state, "read_document_fingerprints", fake.read_document_fingerprints)
    return fake


def _bookmarks(repo):
    """`(graph, structured)` -- each store's OWN bookmark, never the legacy
    cursor, so an assertion on it proves the run wrote it."""
    marks = vs.read_bookmarks(repo, vault_id=VAULT_ID)
    return marks.graph, marks.structured


def test_head_sha_returns_the_current_commit(repo):
    (repo / "a.txt").write_text("x")
    _commit_all(repo, "first")

    sha = vs.head_sha(repo)

    log = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
    assert sha == log


def test_head_sha_raises_a_clear_error_when_the_repo_has_no_commits_yet(repo):
    """Exactly the state `artmind init` leaves a fresh vault in (`git init`,
    never a commit) -- must raise a specific, actionable VaultSyncError, not
    a generic git-command-failed message."""
    with pytest.raises(vs.VaultSyncError, match="no commits yet"):
        vs.head_sha(repo)


def test_diff_name_status_reports_added_files(repo):
    scope = repo / "sub"
    scope.mkdir()
    (scope / "f.txt").write_text("x")
    _commit_all(repo, "first")

    rows = vs._diff_name_status(repo, vs.EMPTY_TREE_SHA, vs.head_sha(repo), scope)

    assert rows == [("A", "sub/f.txt")]


def test_diff_name_status_reports_removed_files(repo):
    scope = repo / "sub"
    scope.mkdir()
    (scope / "f.txt").write_text("x")
    _commit_all(repo, "first")
    base = vs.head_sha(repo)
    (scope / "f.txt").unlink()
    _commit_all(repo, "second")

    rows = vs._diff_name_status(repo, base, vs.head_sha(repo), scope)

    assert rows == [("D", "sub/f.txt")]


def test_diff_name_status_reports_modified_files(repo):
    scope = repo / "sub"
    scope.mkdir()
    (scope / "f.txt").write_text("x")
    _commit_all(repo, "first")
    base = vs.head_sha(repo)
    (scope / "f.txt").write_text("y")
    _commit_all(repo, "second")

    rows = vs._diff_name_status(repo, base, vs.head_sha(repo), scope)

    assert rows == [("M", "sub/f.txt")]


def test_show_returns_none_for_a_path_absent_at_that_revision(repo):
    (repo / "a.txt").write_text("x")
    _commit_all(repo, "first")
    base = vs.head_sha(repo)

    assert vs._show(repo, base, "never_existed.txt") is None


def test_show_returns_the_content_at_that_revision(repo):
    (repo / "a.txt").write_text("hello\n")
    _commit_all(repo, "first")
    base = vs.head_sha(repo)
    (repo / "a.txt").write_text("changed\n")
    _commit_all(repo, "second")

    assert vs._show(repo, base, "a.txt") == "hello\n"


def test_show_raises_when_the_revision_itself_does_not_resolve(repo):
    (repo / "a.txt").write_text("x")
    _commit_all(repo, "first")

    with pytest.raises(vs.VaultSyncError, match="does not resolve"):
        vs._show(repo, "0000000000000000000000000000000000000000", "a.txt")


# ── classify_diff: track A (.artmind/data/kg/**) ────────────────────────────


def _write_doc_folder(kg_dir, domain, docdir, doc_id, extra_files=("chunks.json", "relationships.json")):
    folder = kg_dir / domain / docdir
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "document.json").write_text(f'{{"id": "{doc_id}"}}')
    (folder / "observations.json").write_text("[]")
    for name in extra_files:
        (folder / name).write_text("[]")


def _patch_kg_dir(monkeypatch, vault_dir):
    import paths
    kg_dir = vault_dir / ".artmind" / "data" / "kg"
    monkeypatch.setattr(paths, "KG_DIR", kg_dir)
    return kg_dir


def _patch_structured_text_dir(monkeypatch, vault_dir):
    import paths
    st_dir = vault_dir / ".artmind" / "data" / "structured_text"
    monkeypatch.setattr(paths, "STRUCTURED_TEXT_DIR", st_dir)
    return st_dir


def test_classify_diff_replays_an_added_document_folder(repo, monkeypatch):
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _commit_all(repo, "add doc1")

    plan = vs.classify_diff(repo, vs.EMPTY_TREE_SHA, vs.head_sha(repo))

    assert plan.replay_docs == [("banking", "doc1")]
    assert plan.retract == []


def test_classify_diff_replays_a_modified_document_folder(repo, monkeypatch):
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _commit_all(repo, "add doc1")
    base = vs.head_sha(repo)
    (kg_dir / "banking" / "doc1" / "observations.json").write_text('[{"key": "x"}]')
    _commit_all(repo, "edit doc1")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.replay_docs == [("banking", "doc1")]


def test_classify_diff_retracts_a_removed_document_folder(repo, monkeypatch):
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _commit_all(repo, "add doc1")
    base = vs.head_sha(repo)
    import shutil
    shutil.rmtree(kg_dir / "banking" / "doc1")
    _commit_all(repo, "remove doc1")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.replay_docs == []
    assert plan.retract == [("banking", "docid-1")]


def test_classify_diff_does_not_retract_a_moved_documents_id(repo, monkeypatch):
    """A moved/renamed note keeps its doc id; its staging folder's name
    changes, so git sees the old folder deleted and a new one added in the
    same commit. Retracting the id (read from the old folder's document.json
    at base) would demote the document `sync()` just replayed under its new
    folder name (item 2, spec 2026-09-27)."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "old-name", "docid-1")
    _commit_all(repo, "add doc1")
    base = vs.head_sha(repo)
    import shutil
    shutil.rmtree(kg_dir / "banking" / "old-name")
    _write_doc_folder(kg_dir, "banking", "new-name", "docid-1")
    _commit_all(repo, "rename doc1's folder")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.replay_docs == [("banking", "new-name")]
    assert plan.retract == []


def test_classify_diff_does_not_retract_when_the_new_folder_already_exists_at_head(repo, monkeypatch):
    """The new folder was added (and already replayed) in an earlier sync;
    this run's diff range only contains the old folder's removal. The id is
    still live at `head` under the new folder, so it must not be retracted
    even though this diff range has no add for it (item 2's two-run case)."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "old-name", "docid-1")
    _commit_all(repo, "add under old name")
    _write_doc_folder(kg_dir, "banking", "new-name", "docid-1")
    _commit_all(repo, "add under new name (an earlier sync already replayed this)")
    base = vs.head_sha(repo)
    import shutil
    shutil.rmtree(kg_dir / "banking" / "old-name")
    _commit_all(repo, "remove the old folder")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.replay_docs == []
    assert plan.retract == []


def _rm_folder(kg_dir, domain, docdir):
    import shutil
    shutil.rmtree(kg_dir / domain / docdir)


@pytest.mark.parametrize("new_domain, old_domain", [("a_new", "z_old"), ("z_new", "a_old")])
def test_classify_diff_does_not_retract_an_id_that_moved_to_another_domain(repo, monkeypatch, new_domain, old_domain):
    """A domain change (`ingest sync --setDomain`) writes the folder under the
    new domain and removes the old domain's. `retract_document` demotes
    `:Document {id}` by id alone, so retracting the old domain's id would
    demote the node the new domain's folder just replayed. Independent of
    which domain sorts first."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, old_domain, "note", "docid-1")
    _commit_all(repo, "add")
    base = vs.head_sha(repo)
    _rm_folder(kg_dir, old_domain, "note")
    _write_doc_folder(kg_dir, new_domain, "note", "docid-1")
    _commit_all(repo, "move to another domain")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.replay_docs == [(new_domain, "note")]
    assert plan.retract == []


def test_classify_diff_does_not_retract_an_id_already_live_in_another_domain_at_head(repo, monkeypatch):
    """The new domain's folder was replayed by an earlier sync; this range only
    holds the old domain's removal."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "old_dom", "note", "docid-1")
    _commit_all(repo, "add")
    _write_doc_folder(kg_dir, "new_dom", "note", "docid-1")
    _commit_all(repo, "added under the new domain (already replayed)")
    base = vs.head_sha(repo)
    _rm_folder(kg_dir, "old_dom", "note")
    _commit_all(repo, "remove the old domain's folder")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.replay_docs == []
    assert plan.retract == []


def test_classify_diff_still_retracts_when_only_another_id_lives_elsewhere(repo, monkeypatch):
    """A genuine retraction is unaffected: the removed id is live nowhere at
    head, whatever other documents other domains hold."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "old_dom", "note", "docid-1")
    _write_doc_folder(kg_dir, "new_dom", "other", "docid-2")
    _commit_all(repo, "add")
    base = vs.head_sha(repo)
    _rm_folder(kg_dir, "old_dom", "note")
    _commit_all(repo, "remove")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.retract == [("old_dom", "docid-1")]


def _git(path, *args):
    subprocess.run(["git", *args], cwd=path, check=True, capture_output=True)


def test_two_clones_a_domain_change_leaves_the_document_live_in_the_new_domain(tmp_path, monkeypatch):
    """Real git, two clones, only Neo4j faked (an in-memory graph whose retract
    demotes by id alone, like `retract_document`'s Cypher). Machine A moves a
    note's staging folder to another domain in a later commit; machine B pulls
    and syncs: the document must end up live under the NEW domain, and no
    retraction may be sent for it."""
    import artmind.ingest as ing
    import artmind.table2graph as t2g

    origin, a, b = tmp_path / "origin.git", tmp_path / "a", tmp_path / "b"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    for clone in (a, b):
        subprocess.run(["git", "clone", "-q", str(origin), str(clone)], check=True, capture_output=True)
        _git(clone, "config", "user.email", "t@example.com")
        _git(clone, "config", "user.name", "T")
    (a / ".artmind").mkdir()
    (a / ".artmind" / "vault.yaml").write_text(f'vault_id: "{VAULT_ID}"\n')
    kg_a = a / ".artmind" / "data" / "kg"
    _write_doc_folder(kg_a, "general", "note", "docid-1")
    _commit_all(a, "ingest")
    _git(a, "push", "-q", "origin", "HEAD")
    _git(b, "pull", "-q", "origin", "HEAD")

    live: dict[str, str] = {}  # doc id -> domain of the node currently labelled :Document
    retractions: list[tuple[str, str]] = []

    def fake_write(folder, domain, defer_rebuild=False):
        import json
        live[json.loads((folder / "document.json").read_text())["id"]] = domain
        return {"deferred_keys": [], "unembedded_chunk_ids": []}

    def fake_retract(doc_id, domain):
        retractions.append((doc_id, domain))
        live.pop(doc_id, None)  # by id only: the real MATCH has no domain filter
        return {"doc_id": doc_id, "domain": domain, "affected_keys": []}

    monkeypatch.setattr(ing, "_write_to_neo4j", fake_write)
    monkeypatch.setattr(ing, "retract_document", fake_retract)
    monkeypatch.setattr(t2g, "_rebuild_in_batches", lambda keys, groups=None, link_canonicals=None: {})
    monkeypatch.setattr(ing, "_sweep_embeddings", lambda domain, keys: 0)
    monkeypatch.setattr(ing, "_sweep_passages", lambda **kw: 0)
    _patch_structured_text_dir(monkeypatch, b)
    _patch_kg_dir(monkeypatch, b)
    vs.sync(b, bootstrap_empty=True)
    assert live == {"docid-1": "general"}

    (kg_a / "technical").mkdir()
    _git(a, "mv", ".artmind/data/kg/general/note", ".artmind/data/kg/technical/note")
    _commit_all(a, "change domain")
    _git(a, "push", "-q", "origin", "HEAD")
    _git(b, "pull", "-q", "origin", "HEAD")
    result = vs.sync(b)

    assert retractions == []
    assert live == {"docid-1": "technical"}
    assert result["replayed"] == 1 and result["retracted"] == 0


# ── _document_ids_at_head: never sends a path through cat-file (re-review item 1) ─


def test_document_ids_at_head_handles_a_missing_document_json_in_a_spaced_folder_name(repo, monkeypatch):
    """A folder name with a space, whose observations.json is present but
    document.json is not: `git show head:.../x y/document.json` (or any
    path-based cat-file spec) replies '... missing', and the old parser's
    `int(b"missing")` blew up with ValueError. The fixed parser never sends
    a path to cat-file at all -- only oids ls-tree already proved exist --
    so this folder simply contributes no id, and does not crash."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    folder = kg_dir / "banking" / "x y"
    folder.mkdir(parents=True)
    (folder / "observations.json").write_text("[]")
    _commit_all(repo, "folder with a space, no document.json")

    kg_rel = kg_dir.relative_to(repo)
    result = vs._document_ids_at_head(repo, vs.head_sha(repo), kg_rel, ["banking"])

    assert result.get("banking", set()) == set()


def test_document_ids_at_head_skips_a_non_object_document_json(repo, monkeypatch):
    """document.json that parses as valid JSON but isn't an object (e.g. a
    bare list) must be skipped, not crash on `.get`/`[...]`."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    folder = kg_dir / "banking" / "doc1"
    folder.mkdir(parents=True)
    (folder / "document.json").write_text("[]")
    (folder / "observations.json").write_text("[]")
    _commit_all(repo, "document.json is a list, not an object")

    kg_rel = kg_dir.relative_to(repo)
    result = vs._document_ids_at_head(repo, vs.head_sha(repo), kg_rel, ["banking"])

    assert result.get("banking", set()) == set()


def test_document_ids_at_head_reads_non_ascii_folders_and_multiline_content(repo, monkeypatch):
    """Regression pin: a non-ASCII folder name and a document.json blob
    containing embedded newlines (pretty-printed JSON) must both be read
    correctly -- the parser reads exactly `size` bytes by byte length, never
    by line, and oids (not paths) survive non-ASCII names untouched."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    folder = kg_dir / "banking" / "café"
    folder.mkdir(parents=True)
    (folder / "document.json").write_text('{\n  "id": "docid-café"\n}\n')
    (folder / "observations.json").write_text("[]")
    _commit_all(repo, "non-ascii folder, multiline document.json")

    kg_rel = kg_dir.relative_to(repo)
    result = vs._document_ids_at_head(repo, vs.head_sha(repo), kg_rel, ["banking"])

    assert result == {"banking": {"docid-café"}}


def test_classify_diff_ignores_a_removed_table_folder(repo, monkeypatch):
    """Spec 2026-09-26 §5 R4: `.artmind/data/kg/*/table__*/` is gitignored,
    and "Track A of the sync spec no longer sees them; track B regenerates
    them locally." A table__<name> folder removed directly -- e.g. by the
    `git rm -r --cached` that `vault doctor` prints as the fix for a
    newly-ignored path that's still tracked -- must not be replayed or
    retracted by track A; only track B's structured-text diff may retract a
    table now."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "table__accounts", "table:banking:accounts")
    _commit_all(repo, "add table")
    base = vs.head_sha(repo)
    import shutil
    shutil.rmtree(kg_dir / "banking" / "table__accounts")
    _commit_all(repo, "remove table folder")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.retract == []
    assert plan.replay_docs == []


def test_classify_diff_ignores_an_added_table_folder(repo, monkeypatch):
    """Symmetric with the removal case above (spec §5 R4): a newly-committed
    table__<name> folder must not be replayed by track A either -- it's a
    pure function of the structured-text CSV/mapping, regenerated locally by
    track B."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "table__accounts", "table:banking:accounts")
    _commit_all(repo, "add table")

    plan = vs.classify_diff(repo, vs.EMPTY_TREE_SHA, vs.head_sha(repo))

    assert plan.replay_docs == []


def test_classify_diff_replays_a_folder_when_only_another_file_changed(repo, monkeypatch):
    """Spec 2026-09-26 §14 A4: any file changing inside a document folder
    replays it, not only observations.json."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _commit_all(repo, "add doc1")
    base = vs.head_sha(repo)
    (kg_dir / "banking" / "doc1" / "chunks.json").write_text('[{"id": "c1"}]')
    _commit_all(repo, "edit chunks only")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.replay_docs == [("banking", "doc1")]
    assert plan.retract == []


def test_classify_diff_replays_a_folder_committed_in_two_halves(repo, monkeypatch):
    """The timer commit caught document.json + observations.json; the next
    commit brings chunks.json and relationships.json. The second commit must
    replay the folder again, or a local-Neo4j receiver never sees them."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1", extra_files=())
    _commit_all(repo, "first half")
    base = vs.head_sha(repo)
    for name in ("chunks.json", "relationships.json"):
        (kg_dir / "banking" / "doc1" / name).write_text("[]")
    _commit_all(repo, "second half")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.replay_docs == [("banking", "doc1")]


def test_classify_diff_replays_on_a_nested_chunk_cache_change(repo, monkeypatch):
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _commit_all(repo, "add doc1")
    base = vs.head_sha(repo)
    cache = kg_dir / "banking" / "doc1" / "chunks" / "sha1"
    cache.mkdir(parents=True)
    (cache / "0.json").write_text("{}")
    _commit_all(repo, "chunk cache")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.replay_docs == [("banking", "doc1")]


def test_classify_diff_waits_for_observations_before_replaying(repo, monkeypatch):
    """A folder committed with document.json but no observations.json yet
    has nothing to replay; the commit that adds observations.json will."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    folder = kg_dir / "banking" / "doc1"
    folder.mkdir(parents=True)
    (folder / "document.json").write_text('{"id": "docid-1"}')
    _commit_all(repo, "half a folder")

    plan = vs.classify_diff(repo, vs.EMPTY_TREE_SHA, vs.head_sha(repo))

    assert plan.replay_docs == []
    assert plan.retract == []


def test_classify_diff_ignores_tracked_atomic_write_scratch(repo, monkeypatch):
    """`.artmind-tmp`/`.artmind-old` are gitignored (R4); one that got tracked
    anyway is never a document of its own."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1.artmind-tmp", "docid-1")
    _commit_all(repo, "scratch got committed")

    plan = vs.classify_diff(repo, vs.EMPTY_TREE_SHA, vs.head_sha(repo))

    assert plan.replay_docs == []


def test_classify_diff_retracts_when_observations_deleted_but_other_files_remain(repo, monkeypatch):
    """observations.json gone since `base` means retract, even when a
    sibling file in the same folder changed in the same range (grouping by
    folder must not turn a deletion into a replay)."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _commit_all(repo, "add doc1")
    base = vs.head_sha(repo)
    (kg_dir / "banking" / "doc1" / "observations.json").unlink()
    (kg_dir / "banking" / "doc1" / "chunks.json").write_text('[{"id": "x"}]')
    _commit_all(repo, "remove observations, edit chunks")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.replay_docs == []
    assert plan.retract == [("banking", "docid-1")]


def test_classify_diff_scopes_to_requested_domains(repo, monkeypatch):
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _write_doc_folder(kg_dir, "legal", "doc2", "docid-2")
    _commit_all(repo, "add both")

    plan = vs.classify_diff(repo, vs.EMPTY_TREE_SHA, vs.head_sha(repo), domains=["banking"])

    assert plan.replay_docs == [("banking", "doc1")]


# ── classify_diff: track B (.artmind/data/structured_text/**) ───────────────


def test_classify_diff_regenerates_an_added_table_csv(repo, monkeypatch):
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    (st_dir / "banking").mkdir(parents=True)
    (st_dir / "banking" / "accounts.csv").write_text("id\n1\n")
    (st_dir / "manifest.json").write_text("{}")
    _commit_all(repo, "add table text")

    plan = vs.classify_diff(repo, vs.EMPTY_TREE_SHA, vs.head_sha(repo))

    assert plan.regenerate_tables == [("banking", "accounts")]


def test_classify_diff_retracts_a_removed_table_csv(repo, monkeypatch):
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    (st_dir / "banking").mkdir(parents=True)
    (st_dir / "banking" / "accounts.csv").write_text("id\n1\n")
    (st_dir / "manifest.json").write_text("{}")
    _commit_all(repo, "add table text")
    base = vs.head_sha(repo)
    (st_dir / "banking" / "accounts.csv").unlink()
    _commit_all(repo, "remove table text")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.regenerate_tables == []
    assert plan.retract == [("banking", "table:banking:accounts")]


def test_classify_diff_manifest_only_change_triggers_nothing(repo, monkeypatch):
    """Documented scoping decision (not an oversight): manifest.json is a
    single shared file, not "under a given table's export" -- a
    manifest-only change with no accompanying CSV diff regenerates nothing
    in this version."""
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    (st_dir / "banking").mkdir(parents=True)
    (st_dir / "banking" / "accounts.csv").write_text("id\n1\n")
    (st_dir / "manifest.json").write_text("{}")
    _commit_all(repo, "add table text")
    base = vs.head_sha(repo)
    (st_dir / "manifest.json").write_text('{"changed": true}')
    _commit_all(repo, "edit manifest only")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.regenerate_tables == []


def test_classify_diff_dedupes_a_table_retracted_from_both_tracks(repo, monkeypatch):
    """If a table__* folder AND its structured-text CSV are both removed in
    the same diff, the table is retracted once, not twice -- track A now
    ignores the table__* folder's own removal entirely (spec §5 R4), so
    track B's CSV deletion is the sole source of the retraction; this test
    guards against it somehow being counted twice via that one path."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "table__accounts", "table:banking:accounts")
    (st_dir / "banking").mkdir(parents=True)
    (st_dir / "banking" / "accounts.csv").write_text("id\n1\n")
    (st_dir / "manifest.json").write_text("{}")
    _commit_all(repo, "add both")
    base = vs.head_sha(repo)
    import shutil
    shutil.rmtree(kg_dir / "banking" / "table__accounts")
    (st_dir / "banking" / "accounts.csv").unlink()
    _commit_all(repo, "remove both")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.retract == [("banking", "table:banking:accounts")]


def test_classify_diff_never_sees_track_bs_uncommitted_output_in_the_same_run(repo, monkeypatch):
    """§5's core sequencing correctness property (spec §12's second test
    case): `classify_diff` reads committed git history only (`git diff`
    between two fixed revisions) -- it is structurally incapable of seeing
    files track B has written to the working tree but not yet committed,
    regardless of when in a `sync()` run it's called. This test proves the
    property directly: write a FRESH, uncommitted table__* folder (exactly
    what track B's regenerate step produces mid-run -- see `sync()`), and
    confirm classify_diff's track-A pass does not report it as an added
    document folder -- an uncommitted file simply cannot appear in any
    `base..head` diff."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    (repo / "a.txt").write_text("x")
    _commit_all(repo, "first")
    base = vs.head_sha(repo)
    head = vs.head_sha(repo)  # no new commit -- this run's diff_range is fixed and empty

    # Simulate track B having just written fresh output mid-run, uncommitted.
    _write_doc_folder(kg_dir, "banking", "table__accounts", "table:banking:accounts")

    plan = vs.classify_diff(repo, base, head)

    assert plan.replay_docs == [], (
        "an uncommitted table__* folder must never be picked up as a track-A "
        "replay within the same run that just wrote it"
    )


def test_classify_diff_raises_if_removed_folder_never_existed_at_base(monkeypatch, tmp_path):
    """Defensive: should be unreachable in practice -- git cannot report a
    `D` status for a path that was absent at BOTH diff endpoints, so this
    monkeypatches `_diff_name_status`/`_show` directly to simulate the
    impossible case, rather than trying (and failing) to construct it via
    real git commands. Fail loud rather than silently guess if it ever
    somehow occurs.

    `paths.KG_DIR` is patched like every other test that touches it, so the
    mocked `_diff_name_status` row below is a realistic vault_dir-relative
    path (matching what git itself would return -- see its docstring) rather
    than leaning on a since-removed "unscoped root" fallback."""
    kg_dir = _patch_kg_dir(monkeypatch, tmp_path)

    removed_path = str((kg_dir / "banking" / "doc1" / "observations.json").relative_to(tmp_path))
    monkeypatch.setattr(vs, "_diff_name_status", lambda *a, **k: [("D", removed_path)])
    monkeypatch.setattr(vs, "_present_at", lambda *a, **k: [])
    monkeypatch.setattr(vs, "_show", lambda *a, **k: None)

    with pytest.raises(vs.VaultSyncError, match="wasn't present"):
        vs.classify_diff(tmp_path, "base-sha", "head-sha")


def test_classify_diff_scopes_to_a_domain_ancestor(repo, monkeypatch):
    """Requesting domain "banking" must also match a folder at the
    hierarchical child domain "banking.retail" (descendant matching,
    consistent with domain scoping elsewhere in this codebase)."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking.retail", "doc1", "docid-1")
    _commit_all(repo, "add doc1")

    plan = vs.classify_diff(repo, vs.EMPTY_TREE_SHA, vs.head_sha(repo), domains=["banking"])

    assert plan.replay_docs == [("banking.retail", "doc1")]


def test_classify_diff_ignores_document_json_changing_alongside_observations(repo, monkeypatch):
    """document.json's own diff row must never be double-processed as a
    second replay entry -- only observations.json's status decides."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _commit_all(repo, "add doc1")
    base = vs.head_sha(repo)
    (kg_dir / "banking" / "doc1" / "document.json").write_text('{"id": "docid-1", "title": "renamed"}')
    (kg_dir / "banking" / "doc1" / "observations.json").write_text('[{"key": "y"}]')
    _commit_all(repo, "edit both document.json and observations.json")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.replay_docs == [("banking", "doc1")]


# ── sync(): bootstrap ────────────────────────────────────────────────────────


def test_sync_refuses_without_marker_or_bootstrap_flag(repo, monkeypatch):
    _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    (repo / "a.txt").write_text("x")
    _commit_all(repo, "first")

    with pytest.raises(vs.VaultSyncError, match="bootstrapEmpty"):
        vs.sync(repo)


def test_sync_bootstrap_synced_stamps_the_cursor_without_replaying(repo, monkeypatch):
    _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    (repo / "a.txt").write_text("x")
    _commit_all(repo, "first")
    result = vs.sync(repo, bootstrap_synced=True)

    head = vs.head_sha(repo)
    assert (result["graph_bookmark"], result["structured_bookmark"]) == (head, head)
    assert _bookmarks(repo) == (head, head)


def test_sync_bootstrap_synced_dry_run_writes_nothing(repo, monkeypatch):
    _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    (repo / "a.txt").write_text("x")
    _commit_all(repo, "first")
    from artmind.vault import VaultLayout, read_state

    vs.sync(repo, bootstrap_synced=True, dry_run=True)

    assert read_state(VaultLayout(repo)) == {}


def test_sync_dry_run_reports_counts_and_writes_nothing(repo, monkeypatch):
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _commit_all(repo, "add doc1")
    from artmind.vault import VaultLayout, read_state

    result = vs.sync(repo, bootstrap_empty=True, dry_run=True)

    assert result["replay"] == 1
    assert read_state(VaultLayout(repo)) == {}


# ── sync(): the full sequencing, with Neo4j/table2graph mocked ──────────────


def _patch_ingest_and_projection(monkeypatch, deferred_keys_by_doc=None, retract_results=None):
    """Mocks the graph-touching seams `sync()` calls, so these tests stay
    hermetic (no real Neo4j) while still asserting on what was actually
    called and with what -- never on a summary count alone (CLAUDE.md)."""
    import artmind.ingest as ing
    import artmind.table2graph as t2g

    calls = {"write_to_neo4j": [], "retract_document": [], "rebuild_in_batches": [], "rebuild_groups": [], "rebuild_links": [], "sweeps": []}

    def _fake_write(doc_kg_dir, domain, defer_rebuild=False):
        calls["write_to_neo4j"].append((str(doc_kg_dir), domain))
        keys = (deferred_keys_by_doc or {}).get(doc_kg_dir.name, [])
        return {"deferred_keys": keys, "unembedded_chunk_ids": []}

    def _fake_retract(doc_id, domain):
        calls["retract_document"].append((doc_id, domain))
        result = (retract_results or {}).get(doc_id, {"affected_keys": []})
        return {"doc_id": doc_id, "domain": domain, **result}

    def _fake_rebuild_in_batches(keys, groups=None, link_canonicals=None):
        calls["rebuild_in_batches"].append(sorted(keys))
        calls["rebuild_groups"].append(groups)
        calls["rebuild_links"].append(link_canonicals)
        return {"rebuilt": len(keys), "deleted": 0, "absent": 0, "keys": len(keys), "batches": 1}

    monkeypatch.setattr(ing, "_write_to_neo4j", _fake_write)
    monkeypatch.setattr(ing, "retract_document", _fake_retract)
    monkeypatch.setattr(t2g, "_rebuild_in_batches", _fake_rebuild_in_batches)
    monkeypatch.setattr(ing, "_sweep_embeddings", lambda domain, keys: calls["sweeps"].append(("entities", domain)) or 0)
    monkeypatch.setattr(ing, "_sweep_passages", lambda **kw: calls["sweeps"].append(("chunks", kw.get("domain"))) or 0)
    return calls


def test_sync_replays_an_added_document_folder_and_advances_the_cursor(repo, monkeypatch):
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _commit_all(repo, "add doc1")
    calls = _patch_ingest_and_projection(
        monkeypatch, deferred_keys_by_doc={"doc1": [["Acme", "ORG", "banking"]]}
    )

    result = vs.sync(repo, bootstrap_empty=True)

    assert [(Path(p).name, d) for p, d in calls["write_to_neo4j"]] == [("doc1", "banking")]
    assert not calls["write_to_neo4j"][0][0].startswith(str(kg_dir)), "replays from a scratch copy of HEAD"
    assert calls["rebuild_in_batches"] == [[("Acme", "ORG", "banking")]]
    assert ("entities", "banking") in calls["sweeps"]
    assert ("chunks", "banking") in calls["sweeps"]
    head = vs.head_sha(repo)
    assert (result["graph_bookmark"], result["structured_bookmark"]) == (head, head)
    assert _bookmarks(repo) == (head, head)


def test_sync_no_longer_sweeps_a_topic_index(repo, monkeypatch):
    """Spec 2026-11-10 §5.2: the `:TopicPage` graph copy is gone, so a sync reports no topic index."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _commit_all(repo, "add doc1")
    _patch_ingest_and_projection(monkeypatch)
    assert "topic_index" not in vs.sync(repo, bootstrap_empty=True, domains=["banking"])


def test_domain_scoped_sync_does_not_advance_the_cursor(repo, monkeypatch):
    """A `--domain`-scoped sync must not write `last_synced_commit`: doing so
    would leave changes to OTHER domains in base..head permanently
    unapplied on this machine -- silent data loss (item 3). A later
    unscoped sync must still see, and apply, the other domain's change."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _commit_all(repo, "add banking doc")
    calls = _patch_ingest_and_projection(monkeypatch)

    first = vs.sync(repo, bootstrap_empty=True)
    assert first["cursor_advanced"] is True
    checkpoint = vs.head_sha(repo)
    assert _bookmarks(repo) == (checkpoint, checkpoint)

    _write_doc_folder(kg_dir, "banking", "doc2", "docid-2")
    _write_doc_folder(kg_dir, "legal", "doc3", "docid-3")
    _commit_all(repo, "add banking doc2 and legal doc3")
    calls["write_to_neo4j"].clear()

    scoped = vs.sync(repo, domains=["banking"])

    assert [Path(p).name for p, _ in calls["write_to_neo4j"]] == ["doc2"]
    assert scoped["cursor_advanced"] is False
    assert (scoped["graph_bookmark"], scoped["structured_bookmark"]) == (checkpoint, checkpoint)
    assert "note" in scoped and scoped["note"]
    assert _bookmarks(repo) == (checkpoint, checkpoint)

    calls["write_to_neo4j"].clear()
    full = vs.sync(repo)

    # Re-applies doc2 too -- idempotent -- since the cursor never moved past
    # `checkpoint`; doc3 is the change that would otherwise have been lost.
    assert {Path(p).name for p, _ in calls["write_to_neo4j"]} == {"doc2", "doc3"}
    assert full["cursor_advanced"] is True
    assert _bookmarks(repo) == (vs.head_sha(repo), vs.head_sha(repo))


def test_sync_rejects_bootstrap_synced_combined_with_domain(repo, monkeypatch):
    """--bootstrapSynced stamps the WHOLE vault's cursor at head with no
    replay at all -- there is no such thing as a domain-scoped stamp, so the
    combination must be refused up front rather than silently stamping the
    cursor as if every domain were current (re-review item 3)."""
    _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    (repo / "a.txt").write_text("x")
    _commit_all(repo, "first")

    with pytest.raises(vs.VaultSyncError, match="bootstrapSynced"):
        vs.sync(repo, bootstrap_synced=True, domains=["banking"])

    from artmind.vault import VaultLayout, read_state
    assert read_state(VaultLayout(repo)) == {}


def test_domain_scoped_bootstrap_empty_note_says_to_rerun_bootstrap_empty(repo, monkeypatch):
    """When there is no prior cursor at all (`last_synced` is None), the
    follow-up sync that will pick up the other domains isn't just "a later
    unscoped `vault sync`" -- an unscoped sync with no --bootstrapEmpty would
    itself raise "no last_synced_commit recorded yet". The note must say to
    re-run with --bootstrapEmpty (re-review item 3)."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _write_doc_folder(kg_dir, "legal", "doc2", "docid-2")
    _commit_all(repo, "add both domains, never synced before")
    _patch_ingest_and_projection(monkeypatch)

    result = vs.sync(repo, bootstrap_empty=True, domains=["banking"])

    assert result["cursor_advanced"] is False
    assert "--bootstrapEmpty" in result["note"]


def test_sync_dry_run_reports_cursor_would_advance(repo, monkeypatch):
    """A scoped dry run must say the cursor would NOT advance if run for
    real; an unscoped one must say it would (re-review item 3)."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _commit_all(repo, "add doc1")

    scoped = vs.sync(repo, bootstrap_empty=True, domains=["banking"], dry_run=True)
    assert scoped["cursor_would_advance"] is False

    unscoped = vs.sync(repo, bootstrap_empty=True, dry_run=True)
    assert unscoped["cursor_would_advance"] is True


def test_sync_retracts_a_removed_document_folder(repo, monkeypatch):
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _commit_all(repo, "add doc1")
    base = vs.head_sha(repo)
    import shutil
    shutil.rmtree(kg_dir / "banking" / "doc1")
    _commit_all(repo, "remove doc1")
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": base})

    calls = _patch_ingest_and_projection(
        monkeypatch, retract_results={"docid-1": {"affected_keys": [["Acme", "ORG", "banking"]]}}
    )

    result = vs.sync(repo)

    assert calls["retract_document"] == [("docid-1", "banking")]
    assert calls["rebuild_in_batches"] == [[("Acme", "ORG", "banking")]]
    assert result["retracted"] == 1


def test_sync_leaves_the_cursor_untouched_on_failure(repo, monkeypatch):
    """§9's all-or-nothing: a transient failure mid-run must not advance
    last_synced_commit -- the next invocation recomputes the identical
    diff_range from scratch."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _commit_all(repo, "add doc1")

    import artmind.ingest as ing

    def _boom(*a, **k):
        raise RuntimeError("neo4j connection dropped")

    monkeypatch.setattr(ing, "_write_to_neo4j", _boom)

    with pytest.raises(RuntimeError, match="neo4j connection dropped"):
        vs.sync(repo, bootstrap_empty=True)

    from artmind.vault import VaultLayout, read_state
    assert read_state(VaultLayout(repo)) == {}


def test_sync_retry_after_a_failure_converges_to_the_same_end_state(repo, monkeypatch):
    """§9/§12's idempotent-retry property: a simulated mid-run failure,
    followed by a second run, converges to the same end state as an
    uninterrupted run would have -- the identical diff_range is recomputed
    from scratch and this time succeeds, advancing the cursor to the same
    HEAD an uninterrupted first attempt would have reached. (The
    redundant-History-version cost §9 names -- a document that had already
    committed once before the failure gets re-demoted-and-rewritten on
    retry -- is a real Neo4j-write-level effect this mocked test cannot
    observe; it is accepted per §9, not asserted away, and not re-proven
    here beyond this convergence property.)"""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _commit_all(repo, "add doc1")
    expected_head = vs.head_sha(repo)

    import artmind.ingest as ing
    monkeypatch.setattr(ing, "_write_to_neo4j", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))

    with pytest.raises(RuntimeError):
        vs.sync(repo, bootstrap_empty=True)

    from artmind.vault import VaultLayout, read_state
    assert read_state(VaultLayout(repo)) == {}

    _patch_ingest_and_projection(monkeypatch, deferred_keys_by_doc={"doc1": [["Acme", "ORG", "banking"]]})
    result = vs.sync(repo, bootstrap_empty=True)

    assert result["graph_bookmark"] == expected_head
    assert _bookmarks(repo) == (expected_head, expected_head)


def test_sync_regenerates_a_table_from_structured_text_diff(repo, monkeypatch):
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    _patch_kg_dir(monkeypatch, repo)
    (st_dir / "banking").mkdir(parents=True)
    (st_dir / "banking" / "accounts.csv").write_text("id\n1\n")
    (st_dir / "manifest.json").write_text("{}")
    _commit_all(repo, "add table text")

    import artmind.table2graph as t2g
    from artmind.structured import registry as structured_registry

    calls = {"import_structured_text": [], "table_to_graph": []}
    monkeypatch.setattr(
        "artmind.structured.text_export.import_structured_text",
        lambda *a, **k: calls["import_structured_text"].append(k.get("tables")) or {"tables_loaded": 1},
    )
    monkeypatch.setattr(
        structured_registry, "get_table",
        lambda table_name, domain=None: {"id": 1, "domain": "banking", "table_name": "accounts"},
    )
    monkeypatch.setattr(t2g, "find_mappings", lambda table_name, domain, mappings_dir=None: [object()])
    monkeypatch.setattr("artmind.temporal.load_schema", lambda domain, schemas_dir=None: {"name": domain})
    monkeypatch.setattr(
        t2g, "table_to_graph",
        lambda row, mapping, **k: calls["table_to_graph"].append(k) or {
            "commit": {"deferred_keys": [("Checking", "ACCOUNT", "banking")]}
        },
    )
    calls2 = _patch_ingest_and_projection(monkeypatch)

    result = vs.sync(repo, bootstrap_empty=True)

    assert calls["import_structured_text"] == [[("banking", "accounts")]]
    assert calls["table_to_graph"][0]["defer_rebuild"] is True
    assert calls2["rebuild_in_batches"] == [[("Checking", "ACCOUNT", "banking")]]
    assert result["regenerated_tables"] == 1


def test_sync_leaves_cursor_untouched_when_track_a_fails_after_track_b_succeeded(repo, monkeypatch):
    """The subtlest interaction risk in this function: track B's work
    (registry rows, staged JSON on disk) happens BEFORE track A runs in the
    same call. A failure in track A after track B already "succeeded" must
    still leave the cursor untouched -- proving §9's all-or-nothing
    guarantee holds regardless of which track is the one that fails."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    (st_dir / "banking").mkdir(parents=True)
    (st_dir / "banking" / "accounts.csv").write_text("id\n1\n")
    (st_dir / "manifest.json").write_text("{}")
    _commit_all(repo, "add doc1 and table text")

    import artmind.ingest as ing
    import artmind.table2graph as t2g
    from artmind.structured import registry as structured_registry

    monkeypatch.setattr(
        "artmind.structured.text_export.import_structured_text",
        lambda *a, **k: {"tables_loaded": 1},
    )
    monkeypatch.setattr(
        structured_registry, "get_table",
        lambda table_name, domain=None: {"id": 1, "domain": "banking", "table_name": "accounts"},
    )
    monkeypatch.setattr(t2g, "find_mappings", lambda table_name, domain, mappings_dir=None: [object()])
    monkeypatch.setattr("artmind.temporal.load_schema", lambda domain, schemas_dir=None: {"name": domain})
    monkeypatch.setattr(
        t2g, "table_to_graph",
        lambda row, mapping, **k: {"commit": {"deferred_keys": [("Checking", "ACCOUNT", "banking")]}},
    )
    monkeypatch.setattr(
        ing, "_write_to_neo4j", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("track A boom"))
    )

    with pytest.raises(RuntimeError, match="track A boom"):
        vs.sync(repo, bootstrap_empty=True)

    from artmind.vault import VaultLayout, read_state
    assert read_state(VaultLayout(repo)) == {}


# ── preflight (spec 2026-09-26 §6 A5) ────────────────────────────────────────


def _conflicting_merge(repo, relpath="a.txt"):
    """Leave `repo` mid-merge with `relpath` conflicted."""
    path = repo / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("base\n")
    _commit_all(repo, "base")
    subprocess.run(["git", "checkout", "-qb", "other"], cwd=repo, check=True)
    path.write_text("theirs\n")
    _commit_all(repo, "theirs")
    subprocess.run(["git", "checkout", "-q", "-"], cwd=repo, check=True)
    path.write_text("ours\n")
    _commit_all(repo, "ours")
    subprocess.run(["git", "merge", "other"], cwd=repo, capture_output=True)  # exits 1: conflict


def test_preflight_refuses_during_a_merge(repo, monkeypatch):
    _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _conflicting_merge(repo)

    with pytest.raises(vs.VaultSyncError, match="merge is in progress"):
        vs.sync(repo, bootstrap_empty=True)

    from artmind.vault import VaultLayout, read_state
    assert read_state(VaultLayout(repo)) == {}


def test_preflight_refuses_bootstrap_synced_during_a_merge_too(repo, monkeypatch):
    """Stamping the cursor mid-merge would record a HEAD the user is about to move."""
    _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _conflicting_merge(repo)

    with pytest.raises(vs.VaultSyncError, match="merge is in progress"):
        vs.sync(repo, bootstrap_synced=True)


def test_preflight_refuses_with_unmerged_paths_even_without_merge_head(repo, monkeypatch):
    """`git merge --abort` never run and MERGE_HEAD deleted by hand (or a
    stash pop conflict): the index still has unmerged entries under
    .artmind/, and a path with a space is named whole (review finding 3:
    the old `.split()` cut it in two)."""
    _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _conflicting_merge(repo, ".artmind/data/kg/banking/doc 1/observations.json")
    (repo / ".git" / "MERGE_HEAD").unlink()

    with pytest.raises(
        vs.VaultSyncError, match=r"unresolved conflicts .*\.artmind/data/kg/banking/doc 1/observations\.json"
    ):
        vs.sync(repo, bootstrap_empty=True)


def test_preflight_ignores_an_unresolved_conflict_outside_artmind(repo, monkeypatch):
    """Spec 2026-09-26 §14 A7: a conflicted note of the user's does not change
    what sync applies, and Obsidian shows it to them."""
    _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _conflicting_merge(repo, "notes/My note.md")
    (repo / ".git" / "MERGE_HEAD").unlink()

    result = vs.sync(repo, bootstrap_synced=True)

    assert result["bootstrap"] == "synced"


def test_preflight_refuses_while_the_ingest_worker_is_running(repo, monkeypatch, tmp_path):
    import fcntl
    import os

    _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    (repo / "a.txt").write_text("x")
    _commit_all(repo, "first")
    pid_file = repo / ".artmind" / "worker.pid"
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    pid_file.write_text(str(os.getpid()))
    # Liveness is the pid file's flock, not the pid number (a recycled pid
    # must not read as alive) -- so hold it the way a real worker would,
    # via a second open file description in this same process.
    holder = open(pid_file, "r+")
    fcntl.flock(holder.fileno(), fcntl.LOCK_EX)
    try:
        with pytest.raises(vs.VaultSyncError, match="ingest worker is running"):
            vs.sync(repo, bootstrap_empty=True)
    finally:
        holder.close()


def test_preflight_ignores_a_stale_worker_pid(repo, monkeypatch, tmp_path):
    _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    (repo / "a.txt").write_text("x")
    _commit_all(repo, "first")
    pid_file = repo / ".artmind" / "worker.pid"
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    pid_file.write_text("999999999")  # no such process

    result = vs.sync(repo, bootstrap_synced=True)
    assert result["bootstrap"] == "synced"


def test_preflight_reads_the_vaults_own_pid_file(repo, monkeypatch, tmp_path):
    """Item 1, second half (phase 1 review finding 7): preflight must check
    `vault_dir`'s own pid file, not only the process-wide
    `paths.WORKER_PID_FILE` -- a live worker recorded under *this vault's
    own* `.artmind/worker.pid` must block sync even when the (irrelevant,
    patched-away) `paths.WORKER_PID_FILE` is unlocked."""
    import fcntl
    import os

    _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    (repo / "a.txt").write_text("x")
    _commit_all(repo, "first")

    import paths
    monkeypatch.setattr(paths, "WORKER_PID_FILE", tmp_path / "unrelated-worker.pid")

    vault_pid_file = repo / ".artmind" / "worker.pid"
    vault_pid_file.parent.mkdir(parents=True, exist_ok=True)
    vault_pid_file.write_text(str(os.getpid()))
    vault_holder = open(vault_pid_file, "r+")
    fcntl.flock(vault_holder.fileno(), fcntl.LOCK_EX)
    try:
        with pytest.raises(vs.VaultSyncError, match="ingest worker is running"):
            vs.sync(repo, bootstrap_synced=True)
    finally:
        vault_holder.close()


def test_preflight_also_checks_the_process_wide_pid_file(repo, monkeypatch, tmp_path):
    """Re-review item 2: with an explicit ARTMIND_HOME outside the vault (a
    supported setup), the worker for THIS vault writes its pid file at the
    process-wide `paths.WORKER_PID_FILE`, not under `vault_dir/.artmind/`.
    Preflight must still catch it -- checking only the vault's own location
    (item 1's fix alone) would miss a live worker entirely in that setup."""
    import fcntl
    import os

    _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    (repo / "a.txt").write_text("x")
    _commit_all(repo, "first")

    import paths
    elsewhere_pid_file = tmp_path / "elsewhere-worker.pid"
    monkeypatch.setattr(paths, "WORKER_PID_FILE", elsewhere_pid_file)
    elsewhere_pid_file.write_text(str(os.getpid()))
    elsewhere_holder = open(elsewhere_pid_file, "r+")
    fcntl.flock(elsewhere_holder.fileno(), fcntl.LOCK_EX)
    try:
        with pytest.raises(vs.VaultSyncError, match="ingest worker is running"):
            vs.sync(repo, bootstrap_synced=True)
    finally:
        elsewhere_holder.close()


def test_preflight_also_checks_the_legacy_data_dir_pid_file(repo, monkeypatch, tmp_path):
    """Re-review item 2: for one release after item 1 moved the pid file
    from DATA_DIR to ARTMIND_HOME, a worker started before the upgrade (and
    still running old code) holds the OLD `DATA_DIR/worker.pid` location.
    Preflight must still catch it."""
    import fcntl
    import os

    _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    (repo / "a.txt").write_text("x")
    _commit_all(repo, "first")

    import paths
    monkeypatch.setattr(paths, "WORKER_PID_FILE", tmp_path / "unrelated-worker.pid")
    legacy_dir = tmp_path / "legacy_data"
    legacy_dir.mkdir()
    monkeypatch.setattr(paths, "DATA_DIR", legacy_dir)
    legacy_pid_file = legacy_dir / "worker.pid"
    legacy_pid_file.write_text(str(os.getpid()))
    legacy_holder = open(legacy_pid_file, "r+")
    fcntl.flock(legacy_holder.fileno(), fcntl.LOCK_EX)
    try:
        with pytest.raises(vs.VaultSyncError, match="ingest worker is running"):
            vs.sync(repo, bootstrap_synced=True)
    finally:
        legacy_holder.close()


# ── apply reads committed content only (spec 2026-09-26 §6 A1) ───────────────


def test_sync_replays_the_committed_observations_not_the_working_tree(repo, monkeypatch):
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    (kg_dir / "banking" / "doc1" / "observations.json").write_text('[{"v": "committed"}]')
    _commit_all(repo, "add doc1")
    # An uncommitted edit on disk (a half-finished ingest, or a merge in the
    # working tree) must not be what gets applied.
    (kg_dir / "banking" / "doc1" / "observations.json").write_text('[{"v": "uncommitted"}]')

    import json

    import artmind.ingest as ing

    seen = []

    def _record(doc_kg_dir, domain, defer_rebuild=False):
        seen.append((doc_kg_dir.name, domain, json.loads((doc_kg_dir / "observations.json").read_text())))
        return {"deferred_keys": [], "unembedded_chunk_ids": []}

    _patch_ingest_and_projection(monkeypatch)
    monkeypatch.setattr(ing, "_write_to_neo4j", _record)

    vs.sync(repo, bootstrap_empty=True)

    assert seen == [("doc1", "banking", [{"v": "committed"}])]


def test_sync_imports_structured_text_from_the_committed_version(repo, monkeypatch):
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    _patch_kg_dir(monkeypatch, repo)
    (st_dir / "banking").mkdir(parents=True)
    (st_dir / "banking" / "accounts.csv").write_text("id\n1\n")
    (st_dir / "manifest.json").write_text('{"tables": []}')
    _commit_all(repo, "add table text")
    (st_dir / "banking" / "accounts.csv").write_text("id\n1\n2\n")  # uncommitted

    import artmind.table2graph as t2g
    from artmind.structured import registry as structured_registry

    seen = {}

    def _fake_import(src_dir=None, *, tables=None):
        seen["csv"] = (src_dir / "banking" / "accounts.csv").read_text()
        seen["manifest"] = (src_dir / "manifest.json").is_file()
        seen["src_dir"] = src_dir
        return {"tables_loaded": 1}

    monkeypatch.setattr("artmind.structured.text_export.import_structured_text", _fake_import)
    monkeypatch.setattr(
        structured_registry, "get_table",
        lambda table_name, domain=None: {"id": 1, "domain": "banking", "table_name": "accounts"},
    )
    monkeypatch.setattr(t2g, "find_mappings", lambda table_name, domain, mappings_dir=None: [object()])
    monkeypatch.setattr("artmind.temporal.load_schema", lambda domain, schemas_dir=None: {"name": domain})
    monkeypatch.setattr(
        t2g, "table_to_graph",
        lambda row, mapping, **k: {"commit": {"deferred_keys": []}},
    )
    _patch_ingest_and_projection(monkeypatch)

    vs.sync(repo, bootstrap_empty=True)

    assert seen["csv"] == "id\n1\n"
    assert seen["manifest"] is True
    assert seen["src_dir"] != st_dir, "must not read the live structured_text dir"


def test_sync_never_commits(repo, monkeypatch):
    """Spec 2026-09-26 D1: regenerated table__* output stays in the working
    tree; HEAD does not move and nothing is staged."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    (st_dir / "banking").mkdir(parents=True)
    (st_dir / "banking" / "accounts.csv").write_text("id\n1\n")
    (st_dir / "manifest.json").write_text("{}")
    _commit_all(repo, "add table text")
    head_before = vs.head_sha(repo)

    import artmind.table2graph as t2g
    from artmind.structured import registry as structured_registry

    staged_dir = kg_dir / "banking" / "table__accounts"

    def _fake_table_to_graph(row, mapping, **k):
        staged_dir.mkdir(parents=True, exist_ok=True)
        (staged_dir / "document.json").write_text('{"id": "table:banking:accounts"}')
        return {"commit": {"deferred_keys": []}}

    monkeypatch.setattr("artmind.structured.text_export.import_structured_text", lambda *a, **k: {})
    monkeypatch.setattr(
        structured_registry, "get_table",
        lambda table_name, domain=None: {"id": 1, "domain": "banking", "table_name": "accounts"},
    )
    monkeypatch.setattr(t2g, "find_mappings", lambda table_name, domain, mappings_dir=None: [object()])
    monkeypatch.setattr("artmind.temporal.load_schema", lambda domain, schemas_dir=None: {"name": domain})
    monkeypatch.setattr(t2g, "table_to_graph", _fake_table_to_graph)
    _patch_ingest_and_projection(monkeypatch)

    vs.sync(repo, bootstrap_empty=True)

    assert vs.head_sha(repo) == head_before
    staged = subprocess.run(
        ["git", "diff", "--cached", "--name-only"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout
    assert staged.strip() == ""
    assert (staged_dir / "document.json").is_file(), "regenerated output is left on disk"


def test_sync_raises_a_clear_error_when_materialize_cannot_archive_the_plan(repo, monkeypatch):
    """`_materialize`'s failure branch: `git archive` exits non-zero when a
    pathspec never existed at `head` (a stale/rewritten plan, or a bug in a
    classifier) -- this must propagate as a `VaultSyncError` naming the
    archive failure, not be silently swallowed or misattributed to some
    other step. Drives it through the public `sync()` API by monkeypatching
    `classify_diff` to return a plan referencing a replay folder that was
    never actually committed, rather than fighting real git diff output to
    construct the scenario."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _commit_all(repo, "add doc1")

    bogus_plan = vs.SyncPlan(base=vs.EMPTY_TREE_SHA, head=vs.head_sha(repo))
    bogus_plan.replay_docs = [("banking", "does-not-exist")]
    monkeypatch.setattr(vs, "classify_diff", lambda *a, **k: bogus_plan)

    with pytest.raises(vs.VaultSyncError, match="git archive"):
        vs.sync(repo, bootstrap_empty=True)

    from artmind.vault import VaultLayout, read_state
    assert read_state(VaultLayout(repo)) == {}


# ── per-table meta (spec 2026-09-26 §5 R5, §6 A1) ─────────────────────────────


def test_meta_suffix_matches_text_export():
    from artmind.structured.text_export import META_SUFFIX

    assert vs._META_SUFFIX == META_SUFFIX


def test_classify_diff_regenerates_a_table_whose_meta_changed(repo, monkeypatch):
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    (st_dir / "banking").mkdir(parents=True)
    (st_dir / "banking" / "accounts.csv").write_text("id\n1\n")
    (st_dir / "banking" / "accounts.meta.json").write_text('{"v": 1}')
    _commit_all(repo, "add table text")
    base = vs.head_sha(repo)
    (st_dir / "banking" / "accounts.meta.json").write_text('{"v": 2}')
    _commit_all(repo, "edit meta only")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.regenerate_tables == [("banking", "accounts")]


def test_classify_diff_regenerates_a_table_once_when_csv_and_meta_both_change(repo, monkeypatch):
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    (st_dir / "banking").mkdir(parents=True)
    (st_dir / "banking" / "accounts.csv").write_text("id\n1\n")
    (st_dir / "banking" / "accounts.meta.json").write_text("{}")
    _commit_all(repo, "add table text")

    plan = vs.classify_diff(repo, vs.EMPTY_TREE_SHA, vs.head_sha(repo))

    assert plan.regenerate_tables == [("banking", "accounts")]


def test_classify_diff_a_removed_table_is_retracted_not_regenerated(repo, monkeypatch):
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    (st_dir / "banking").mkdir(parents=True)
    (st_dir / "banking" / "accounts.csv").write_text("id\n1\n")
    (st_dir / "banking" / "accounts.meta.json").write_text("{}")
    _commit_all(repo, "add table text")
    base = vs.head_sha(repo)
    (st_dir / "banking" / "accounts.csv").unlink()
    (st_dir / "banking" / "accounts.meta.json").write_text('{"v": 2}')
    _commit_all(repo, "drop csv, touch meta")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.regenerate_tables == []
    assert plan.retract == [("banking", "table:banking:accounts")]


def test_sync_materializes_committed_meta_without_a_legacy_manifest(repo, monkeypatch):
    """A1: the import sees the COMMITTED meta, not an uncommitted edit, and a
    vault with no legacy manifest.json at head does not trip `git archive`."""
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    _patch_kg_dir(monkeypatch, repo)
    (st_dir / "banking").mkdir(parents=True)
    (st_dir / "banking" / "accounts.csv").write_text("id\n1\n")
    (st_dir / "banking" / "accounts.meta.json").write_text('{"committed": true}')
    _commit_all(repo, "add table text")
    (st_dir / "banking" / "accounts.meta.json").write_text('{"committed": false}')

    import artmind.table2graph as t2g
    from artmind.structured import registry as structured_registry

    seen = {}

    def _fake_import(src_dir, tables=None):
        seen["tables"] = tables
        seen["meta"] = (src_dir / "banking" / "accounts.meta.json").read_text()
        seen["csv"] = (src_dir / "banking" / "accounts.csv").read_text()
        seen["manifest"] = (src_dir / "manifest.json").exists()
        return {"tables_loaded": 1}

    monkeypatch.setattr("artmind.structured.text_export.import_structured_text", _fake_import)
    monkeypatch.setattr(
        structured_registry, "get_table",
        lambda table_name, domain=None: {"id": 1, "domain": "banking", "table_name": "accounts"},
    )
    monkeypatch.setattr(t2g, "find_mappings", lambda table_name, domain, mappings_dir=None: [object()])
    monkeypatch.setattr("artmind.temporal.load_schema", lambda domain, schemas_dir=None: {"name": domain})
    monkeypatch.setattr(t2g, "table_to_graph", lambda row, mapping, **k: {"commit": {"deferred_keys": []}})
    _patch_ingest_and_projection(monkeypatch)

    vs.sync(repo, bootstrap_empty=True)

    assert seen == {
        "tables": [("banking", "accounts")],
        "meta": '{"committed": true}',
        "csv": "id\n1\n",
        "manifest": False,
    }


# ── NUL-separated git listings (spec 2026-09-26 §14 A5) ─────────────────────


def _cafe_fixture(repo, monkeypatch):
    """A document folder and a table whose names git would C-quote (non-ASCII)
    and a shell would split (a space)."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "Café notes 2026", "docid-cafe")
    (st_dir / "banking").mkdir(parents=True)
    (st_dir / "banking" / "café accounts.csv").write_text("id\n1\n")
    (st_dir / "banking" / "café accounts.meta.json").write_text("{}")
    _commit_all(repo, "add café")
    return kg_dir, st_dir


def test_classify_diff_reads_non_ascii_and_space_names_verbatim(repo, monkeypatch):
    _cafe_fixture(repo, monkeypatch)

    plan = vs.classify_diff(repo, vs.EMPTY_TREE_SHA, vs.head_sha(repo))

    assert plan.replay_docs == [("banking", "Café notes 2026")]
    assert plan.regenerate_tables == [("banking", "café accounts")]


def test_classify_diff_retracts_a_removed_non_ascii_folder(repo, monkeypatch):
    kg_dir, _ = _cafe_fixture(repo, monkeypatch)
    base = vs.head_sha(repo)
    import shutil
    shutil.rmtree(kg_dir / "banking" / "Café notes 2026")
    _commit_all(repo, "remove café notes")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.retract == [("banking", "docid-cafe")]


def test_sync_materializes_non_ascii_names_from_head(repo, monkeypatch):
    _cafe_fixture(repo, monkeypatch)

    import artmind.table2graph as t2g
    from artmind.structured import registry as structured_registry

    seen = {}

    def _fake_import(src_dir=None, *, tables=None):
        seen["files"] = sorted(p.name for p in (src_dir / "banking").iterdir())
        return {"tables_loaded": 1}

    monkeypatch.setattr("artmind.structured.text_export.import_structured_text", _fake_import)
    monkeypatch.setattr(
        structured_registry, "get_table",
        lambda table_name, domain=None: {"id": 1, "domain": "banking", "table_name": "café accounts"},
    )
    monkeypatch.setattr(t2g, "find_mappings", lambda table_name, domain, mappings_dir=None: [object()])
    monkeypatch.setattr("artmind.temporal.load_schema", lambda domain, schemas_dir=None: {"name": domain})
    monkeypatch.setattr(t2g, "table_to_graph", lambda row, mapping, **k: {"commit": {"deferred_keys": []}})
    calls = _patch_ingest_and_projection(monkeypatch)

    vs.sync(repo, bootstrap_empty=True)

    assert seen["files"] == ["café accounts.csv", "café accounts.meta.json"]
    assert [Path(p).name for p, _ in calls["write_to_neo4j"]] == ["Café notes 2026"]


def test_sync_replays_a_folder_whose_chunks_changed_with_the_committed_chunks(repo, monkeypatch):
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _commit_all(repo, "add doc1")
    base = vs.head_sha(repo)
    chunks = kg_dir / "banking" / "doc1" / "chunks.json"
    chunks.write_text('[{"id": "c1", "text": "committed"}]')
    _commit_all(repo, "edit chunks only")
    chunks.write_text('[{"id": "c1", "text": "uncommitted"}]')
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": base})  # after the last commit: state.json stays uncommitted

    import json

    import artmind.ingest as ing

    seen = []
    _patch_ingest_and_projection(monkeypatch)
    monkeypatch.setattr(
        ing, "_write_to_neo4j",
        lambda d, domain, defer_rebuild=False: seen.append((d.name, json.loads((d / "chunks.json").read_text())))
        or {"deferred_keys": [], "unembedded_chunk_ids": []},
    )

    vs.sync(repo)

    assert seen == [("doc1", [{"id": "c1", "text": "committed"}])]


# ── unmapped tables (spec 2026-09-26 §14 A2) ────────────────────────────────


def test_sync_restores_an_unmapped_table_to_the_structured_store_only(repo, monkeypatch):
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    _patch_kg_dir(monkeypatch, repo)
    (st_dir / "banking").mkdir(parents=True)
    (st_dir / "banking" / "accounts.csv").write_text("id\n1\n")
    (st_dir / "banking" / "accounts.meta.json").write_text("{}")
    _commit_all(repo, "add an unmapped table")

    import artmind.table2graph as t2g
    from artmind.structured import registry as structured_registry

    calls = {"import": [], "table_to_graph": []}
    monkeypatch.setattr(
        "artmind.structured.text_export.import_structured_text",
        lambda *a, **k: calls["import"].append(k.get("tables")) or {"tables_loaded": 1},
    )
    monkeypatch.setattr(
        structured_registry, "get_table",
        lambda table_name, domain=None: {"id": 1, "domain": "banking", "table_name": "accounts"},
    )
    monkeypatch.setattr(t2g, "find_mappings", lambda table_name, domain, mappings_dir=None: [])
    monkeypatch.setattr(t2g, "table_to_graph", lambda *a, **k: calls["table_to_graph"].append(a) or {})
    projection = _patch_ingest_and_projection(monkeypatch)

    result = vs.sync(repo, bootstrap_empty=True)

    assert calls["import"] == [[("banking", "accounts")]]
    assert calls["table_to_graph"] == []
    assert projection["rebuild_in_batches"] == []
    assert result["structured_only_tables"] == ["banking/accounts"]
    assert _bookmarks(repo) == (vs.head_sha(repo), vs.head_sha(repo))


def test_sync_ambiguous_mapping_still_raises_and_holds_the_cursor(repo, monkeypatch):
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    _patch_kg_dir(monkeypatch, repo)
    from artmind.vault import VaultLayout, read_state, write_state

    (repo / "README.md").write_text("init")
    _commit_all(repo, "init")
    base = vs.head_sha(repo)
    write_state(VaultLayout(repo), {"last_synced_commit": base})

    (st_dir / "banking").mkdir(parents=True)
    (st_dir / "banking" / "accounts.csv").write_text("id\n1\n")
    (st_dir / "banking" / "accounts.meta.json").write_text("{}")
    _commit_all(repo, "add a table with an ambiguous mapping")

    import artmind.table2graph as t2g
    from artmind.structured import registry as structured_registry

    monkeypatch.setattr(
        "artmind.structured.text_export.import_structured_text",
        lambda *a, **k: {"tables_loaded": 1},
    )
    monkeypatch.setattr(
        structured_registry, "get_table",
        lambda table_name, domain=None: {"id": 1, "domain": "banking", "table_name": "accounts"},
    )
    monkeypatch.setattr(t2g, "find_mappings", lambda table_name, domain, mappings_dir=None: [object(), object()])
    _patch_ingest_and_projection(monkeypatch)

    with pytest.raises(vs.VaultSyncError, match="ambiguous"):
        vs.sync(repo)

    assert read_state(VaultLayout(repo))["last_synced_commit"] == base


def test_sync_mapped_table_with_no_schema_still_raises(repo, monkeypatch):
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    _patch_kg_dir(monkeypatch, repo)
    from artmind.vault import VaultLayout, read_state, write_state

    (repo / "README.md").write_text("init")
    _commit_all(repo, "init")
    base = vs.head_sha(repo)
    write_state(VaultLayout(repo), {"last_synced_commit": base})

    (st_dir / "banking").mkdir(parents=True)
    (st_dir / "banking" / "accounts.csv").write_text("id\n1\n")
    (st_dir / "banking" / "accounts.meta.json").write_text("{}")
    _commit_all(repo, "add a mapped table whose domain has no schema")

    import artmind.table2graph as t2g
    from artmind.structured import registry as structured_registry

    monkeypatch.setattr(
        "artmind.structured.text_export.import_structured_text",
        lambda *a, **k: {"tables_loaded": 1},
    )
    monkeypatch.setattr(
        structured_registry, "get_table",
        lambda table_name, domain=None: {"id": 1, "domain": "banking", "table_name": "accounts"},
    )
    monkeypatch.setattr(t2g, "find_mappings", lambda table_name, domain, mappings_dir=None: [object()])
    monkeypatch.setattr("artmind.temporal.load_schema", lambda domain, schemas_dir=None: {})
    _patch_ingest_and_projection(monkeypatch)

    with pytest.raises(vs.VaultSyncError, match="no schema"):
        vs.sync(repo)

    assert read_state(VaultLayout(repo))["last_synced_commit"] == base


def test_sync_dry_run_refuses_a_mapped_table_with_no_schema(repo, monkeypatch):
    """Item 4: the --dryRun branch checked mappings but never called
    load_schema, so a mapped table whose domain schema was deleted passed
    the dry run and then failed the real run -- exactly the case
    `test_sync_mapped_table_with_no_schema_still_raises` above covers for a
    real sync. dry_run must raise the identical VaultSyncError, not just
    silently under-report."""
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    _patch_kg_dir(monkeypatch, repo)
    from artmind.vault import VaultLayout, read_state, write_state

    (repo / "README.md").write_text("init")
    _commit_all(repo, "init")
    base = vs.head_sha(repo)
    write_state(VaultLayout(repo), {"last_synced_commit": base})

    (st_dir / "banking").mkdir(parents=True)
    (st_dir / "banking" / "accounts.csv").write_text("id\n1\n")
    (st_dir / "banking" / "accounts.meta.json").write_text("{}")
    _commit_all(repo, "add a mapped table whose domain has no schema")

    import artmind.table2graph as t2g

    monkeypatch.setattr(t2g, "find_mappings", lambda table_name, domain, mappings_dir=None: [object()])
    monkeypatch.setattr("artmind.temporal.load_schema", lambda domain, schemas_dir=None: {})

    with pytest.raises(vs.VaultSyncError, match="no schema"):
        vs.sync(repo, dry_run=True)

    assert read_state(VaultLayout(repo))["last_synced_commit"] == base


# ── table sources come from head (review finding 1, spec §14 A1) ─────────────


def _patch_table_sources(monkeypatch, vault_dir):
    """Point TABLE_MAPPINGS_DIR/DOMAIN_SCHEMAS_DIR inside the repo, where a
    real vault has them (`<vault>/.artmind/domains/`)."""
    import paths

    domains = vault_dir / ".artmind" / "domains"
    monkeypatch.setattr(paths, "TABLE_MAPPINGS_DIR", domains / "table_mappings")
    monkeypatch.setattr(paths, "DOMAIN_SCHEMAS_DIR", domains / "schemas")
    return domains / "table_mappings", domains / "schemas"


def _mapping_yaml(pattern, domain=None):
    lines = [f'table: "{pattern}"']
    if domain:
        lines.append(f"domain: {domain}")
    lines += ["entities:", "  acct:", "    class: ACCOUNT", '    name: "{id}"']
    return "\n".join(lines) + "\n"


def _add_table(st_dir, domain, table):
    (st_dir / domain).mkdir(parents=True, exist_ok=True)
    (st_dir / domain / f"{table}.csv").write_text("id\n1\n")
    (st_dir / domain / f"{table}.meta.json").write_text("{}")


def test_sync_projects_a_table_with_the_committed_mapping_and_schema(repo, monkeypatch):
    """Uncommitted edits to the mapping and the schema must not be what track
    B projects with: `head` is the only input (spec §6 A1)."""
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    _patch_kg_dir(monkeypatch, repo)
    maps, schemas = _patch_table_sources(monkeypatch, repo)
    _add_table(st_dir, "banking", "accounts")
    maps.mkdir(parents=True)
    (maps / "accounts.yaml").write_text(_mapping_yaml("acc*"))
    schemas.mkdir(parents=True)
    (schemas / "banking_schema.yaml").write_text("entity_types:\n  ACCOUNT: {kind: recurrent}\n")
    _commit_all(repo, "table, mapping, schema")
    (maps / "accounts.yaml").write_text(_mapping_yaml("nothing_matches_this"))
    (schemas / "banking_schema.yaml").write_text("entity_types:\n  ACCOUNT: {kind: occurrent}\n")

    import artmind.table2graph as t2g
    from artmind.structured import registry as structured_registry

    seen = []
    monkeypatch.setattr("artmind.structured.text_export.import_structured_text", lambda *a, **k: {"tables_loaded": 1})
    monkeypatch.setattr(
        structured_registry, "get_table",
        lambda table_name, domain=None: {"id": 1, "domain": "banking", "table_name": "accounts"},
    )
    monkeypatch.setattr(
        t2g, "table_to_graph",
        lambda row, mapping, **k: seen.append((mapping.tables, k["schema"])) or {"commit": {"deferred_keys": []}},
    )
    _patch_ingest_and_projection(monkeypatch)

    vs.sync(repo, bootstrap_empty=True)

    assert seen == [(["acc*"], {"entity_types": {"ACCOUNT": {"kind": "recurrent"}}})]


def test_sync_reports_a_broken_mapping_with_a_vault_relative_path(repo, monkeypatch):
    """A mapping that fails to parse at `head` must not name the scratch
    copy `find_mappings` was pointed at -- that tempdir is gone by the time
    the user reads the error (Task 9 review follow-up 1)."""
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    _patch_kg_dir(monkeypatch, repo)
    maps, schemas = _patch_table_sources(monkeypatch, repo)
    from artmind.vault import VaultLayout, read_state, write_state

    (repo / "README.md").write_text("init")
    _commit_all(repo, "init")
    base = vs.head_sha(repo)
    write_state(VaultLayout(repo), {"last_synced_commit": base})

    _add_table(st_dir, "banking", "accounts")
    maps.mkdir(parents=True)
    (maps / "accounts.yaml").write_text("table: [\n")
    _commit_all(repo, "add a table with a broken mapping")

    from artmind.structured import registry as structured_registry

    monkeypatch.setattr(
        "artmind.structured.text_export.import_structured_text",
        lambda *a, **k: {"tables_loaded": 1},
    )
    monkeypatch.setattr(
        structured_registry, "get_table",
        lambda table_name, domain=None: {"id": 1, "domain": "banking", "table_name": "accounts"},
    )
    _patch_ingest_and_projection(monkeypatch)

    with pytest.raises(vs.VaultSyncError) as exc_info:
        vs.sync(repo)

    message = str(exc_info.value)
    head = vs.head_sha(repo)
    assert ".artmind/domains/table_mappings/accounts.yaml" in message
    assert "artmind-sync-" not in message
    assert f"(at {head[:12]})" in message
    assert read_state(VaultLayout(repo))["last_synced_commit"] == base


def test_sync_projects_a_table_with_mappings_and_schemas_outside_the_vault(repo, monkeypatch, tmp_path_factory):
    """A mappings/schemas dir outside the vault (an explicit ARTMIND_HOME
    elsewhere) is not versioned with it, so `_dir_at` reads it as is instead
    of materialising a copy from `head` (§14 A1's stated fallback)."""
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    _patch_kg_dir(monkeypatch, repo)
    import paths

    external = tmp_path_factory.mktemp("external_domains")
    maps = external / "table_mappings"
    schemas = external / "schemas"
    maps.mkdir()
    schemas.mkdir()
    monkeypatch.setattr(paths, "TABLE_MAPPINGS_DIR", maps)
    monkeypatch.setattr(paths, "DOMAIN_SCHEMAS_DIR", schemas)

    _add_table(st_dir, "banking", "accounts")
    (maps / "accounts.yaml").write_text(_mapping_yaml("acc*"))
    (schemas / "banking_schema.yaml").write_text("entity_types:\n  ACCOUNT: {kind: recurrent}\n")
    _commit_all(repo, "table only -- mapping/schema live outside the vault")

    import artmind.table2graph as t2g
    from artmind.structured import registry as structured_registry

    seen = []
    monkeypatch.setattr("artmind.structured.text_export.import_structured_text", lambda *a, **k: {"tables_loaded": 1})
    monkeypatch.setattr(
        structured_registry, "get_table",
        lambda table_name, domain=None: {"id": 1, "domain": "banking", "table_name": "accounts"},
    )
    monkeypatch.setattr(
        t2g, "table_to_graph",
        lambda row, mapping, **k: seen.append((mapping.tables, k["schema"])) or {"commit": {"deferred_keys": []}},
    )
    _patch_ingest_and_projection(monkeypatch)

    vs.sync(repo, bootstrap_empty=True)

    assert seen == [(["acc*"], {"entity_types": {"ACCOUNT": {"kind": "recurrent"}}})]


def test_sync_dry_run_lists_an_unmapped_table_as_structured_only(repo, monkeypatch):
    """`--dryRun` must report `structured_only_tables` using the mapping
    committed at `head`, the same source the real run uses (Task 8 review
    Minor 1, deferred until Task 9 landed head-sourced mappings)."""
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    _patch_kg_dir(monkeypatch, repo)
    maps, schemas = _patch_table_sources(monkeypatch, repo)
    maps.mkdir(parents=True)
    schemas.mkdir(parents=True)
    (maps / "accounts.yaml").write_text(_mapping_yaml("nothing_matches_this"))
    _add_table(st_dir, "banking", "accounts")
    _commit_all(repo, "an unmapped table")

    import artmind.table2graph as t2g
    from artmind.structured import registry as structured_registry
    from artmind.vault import VaultLayout, read_state

    called = []
    monkeypatch.setattr(
        "artmind.structured.text_export.import_structured_text",
        lambda *a, **k: called.append("import_structured_text") or {"tables_loaded": 1},
    )
    monkeypatch.setattr(
        structured_registry, "get_table",
        lambda table_name, domain=None: called.append("get_table")
        or {"id": 1, "domain": "banking", "table_name": "accounts"},
    )
    monkeypatch.setattr(
        t2g, "table_to_graph",
        lambda row, mapping, **k: called.append("table_to_graph") or {"commit": {"deferred_keys": []}},
    )

    result = vs.sync(repo, bootstrap_empty=True, dry_run=True)

    assert result["structured_only_tables"] == ["banking/accounts"]
    assert called == []
    assert "last_synced_commit" not in read_state(VaultLayout(repo))


# ── mappings and schemas as sync input (spec 2026-09-26 §14 A1) ─────────────


def _classify(repo, base, domains=None):

    return vs.classify_diff(repo, base, vs.head_sha(repo), domains)


def _mapped_tables_base(repo, monkeypatch, tables=("accounts", "loans"), pattern="acc*"):
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    maps, schemas = _patch_table_sources(monkeypatch, repo)
    for table in tables:
        _add_table(st_dir, "banking", table)
    maps.mkdir(parents=True)
    (maps / "accounts.yaml").write_text(_mapping_yaml(pattern))
    _commit_all(repo, "base")
    return st_dir, maps, schemas, vs.head_sha(repo)


def test_classify_diff_regenerates_tables_whose_mapping_changed(repo, monkeypatch):
    _, maps, _, base = _mapped_tables_base(repo, monkeypatch)
    (maps / "accounts.yaml").write_text(_mapping_yaml("acc*") + "description: edited\n")
    _commit_all(repo, "edit mapping only")

    plan = _classify(repo, base)

    assert plan.regenerate_tables == [("banking", "accounts")]
    assert plan.retract == []


def test_classify_diff_regenerates_tables_an_added_mapping_matches(repo, monkeypatch):
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    maps, _ = _patch_table_sources(monkeypatch, repo)
    _add_table(st_dir, "banking", "accounts")
    _commit_all(repo, "table only")
    base = vs.head_sha(repo)
    maps.mkdir(parents=True)
    (maps / "accounts.yaml").write_text(_mapping_yaml("accounts"))
    _commit_all(repo, "add mapping")

    assert _classify(repo, base).regenerate_tables == [("banking", "accounts")]


def test_classify_diff_retracts_tables_a_removed_mapping_covered(repo, monkeypatch):
    _, maps, _, base = _mapped_tables_base(repo, monkeypatch, tables=("accounts",))
    (maps / "accounts.yaml").unlink()
    _commit_all(repo, "drop mapping")

    plan = _classify(repo, base)

    assert plan.regenerate_tables == []
    assert plan.retract == [("banking", "table:banking:accounts")]


def test_classify_diff_retracts_tables_a_narrowed_mapping_no_longer_covers(repo, monkeypatch):
    _, maps, _, base = _mapped_tables_base(repo, monkeypatch, tables=("accounts", "accruals"))
    (maps / "accounts.yaml").write_text(_mapping_yaml("accounts"))
    _commit_all(repo, "narrow the pattern")

    plan = _classify(repo, base)

    assert plan.regenerate_tables == [("banking", "accounts")]
    assert plan.retract == [("banking", "table:banking:accruals")]


def test_classify_diff_regenerates_the_mapped_tables_of_a_changed_schema(repo, monkeypatch):
    """Its own domain and dotted children (temporal inheritance); not an
    unmapped table, not another domain."""
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    maps, schemas = _patch_table_sources(monkeypatch, repo)
    _add_table(st_dir, "banking", "accounts")
    _add_table(st_dir, "banking", "loans")               # unmapped
    _add_table(st_dir, "banking.retail", "accounts_retail")
    _add_table(st_dir, "legal", "accounts_legal")        # other domain
    maps.mkdir(parents=True)
    (maps / "accounts.yaml").write_text(_mapping_yaml("acc*"))
    schemas.mkdir(parents=True)
    (schemas / "banking_schema.yaml").write_text("entity_types: {}\n")
    _commit_all(repo, "base")
    base = vs.head_sha(repo)
    (schemas / "banking_schema.yaml").write_text("entity_types:\n  ACCOUNT: {kind: recurrent}\n")
    _commit_all(repo, "edit schema")

    plan = _classify(repo, base)

    assert plan.regenerate_tables == [("banking", "accounts"), ("banking.retail", "accounts_retail")]
    assert plan.retract == []


def test_classify_diff_reads_mappings_from_git_not_the_working_tree(repo, monkeypatch):
    _, maps, _, base = _mapped_tables_base(repo, monkeypatch)
    (maps / "accounts.yaml").write_text(_mapping_yaml("acc*") + "description: edited\n")
    _commit_all(repo, "edit mapping")
    (maps / "accounts.yaml").unlink()  # uncommitted

    assert _classify(repo, base).regenerate_tables == [("banking", "accounts")]


def test_classify_diff_regenerates_once_when_csv_and_mapping_both_change(repo, monkeypatch):
    st_dir, maps, _, base = _mapped_tables_base(repo, monkeypatch)
    (st_dir / "banking" / "accounts.csv").write_text("id\n1\n2\n")
    (maps / "accounts.yaml").write_text(_mapping_yaml("acc*") + "description: edited\n")
    _commit_all(repo, "both")

    assert _classify(repo, base).regenerate_tables == [("banking", "accounts")]


def test_classify_diff_scopes_mapping_changes_to_requested_domains(repo, monkeypatch):
    _, maps, _, base = _mapped_tables_base(repo, monkeypatch)
    (maps / "accounts.yaml").unlink()
    _commit_all(repo, "drop mapping")

    plan = _classify(repo, base, domains=["legal"])

    assert plan.regenerate_tables == []
    assert plan.retract == []


def test_sync_retracts_a_table_whose_mapping_was_removed(repo, monkeypatch):
    _patch_kg_dir(monkeypatch, repo)
    _, maps, _, base = _mapped_tables_base(repo, monkeypatch, tables=("accounts",))
    (maps / "accounts.yaml").unlink()
    _commit_all(repo, "drop mapping")
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": base})  # after the last commit: state.json stays uncommitted

    import artmind.table2graph as t2g

    calls = _patch_ingest_and_projection(
        monkeypatch, retract_results={"table:banking:accounts": {"affected_keys": [["1", "ACCOUNT", "banking"]]}}
    )
    monkeypatch.setattr(t2g, "table_to_graph", lambda *a, **k: pytest.fail("a table no mapping names is never projected"))

    result = vs.sync(repo)

    assert calls["retract_document"] == [("table:banking:accounts", "banking")]
    assert calls["rebuild_in_batches"] == [[("1", "ACCOUNT", "banking")]]
    assert result["retracted"] == 1
    assert result["regenerated_tables"] == 0


# ── dry run raises the same ambiguity error the real run does ───────────────


def test_sync_dry_run_raises_on_an_ambiguous_mapping(repo, monkeypatch):
    """Two mappings at `head` matching one table must raise, in dry-run too
    -- the real run already refuses; a dry run that reports the table as
    normal instead of surfacing the ambiguity would mislead the user into
    thinking the sync is safe (Task 9 re-review)."""
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    _patch_kg_dir(monkeypatch, repo)
    maps, schemas = _patch_table_sources(monkeypatch, repo)
    _add_table(st_dir, "banking", "accounts")
    maps.mkdir(parents=True)
    (maps / "acc.yaml").write_text(_mapping_yaml("acc*"))
    (maps / "all.yaml").write_text(_mapping_yaml("*"))
    _commit_all(repo, "two mappings match the same table")

    with pytest.raises(vs.VaultSyncError, match="ambiguous"):
        vs.sync(repo, bootstrap_empty=True, dry_run=True)


# ── pinning the approved failure rules (Task 10 review) ─────────────────────


def test_classify_diff_raises_on_a_mapping_broken_at_head(repo, monkeypatch):
    """A mapping edited into invalid YAML fails the classifier itself (not
    just the later `find_mappings` call in `sync()`'s regenerate loop) --
    the message names the vault-relative path once and the `head` sha once,
    never the scratch tempdir. (A PyYAML error is itself multi-line, so the
    match uses DOTALL rather than pytest.raises' plain `re.search`.)"""
    _, maps, _, base = _mapped_tables_base(repo, monkeypatch, tables=("accounts",))
    (maps / "accounts.yaml").write_text("table: [\n")
    _commit_all(repo, "break the mapping")

    with pytest.raises(
        vs.VaultSyncError, match=re.compile(r"accounts\.yaml.*\(at [0-9a-f]{12}\)", re.DOTALL)
    ) as ei:
        _classify(repo, base)
    assert str(ei.value).count(vs.head_sha(repo)[:12]) == 1


def test_classify_diff_skips_a_mapping_broken_at_base_once_it_is_deleted(repo, monkeypatch):
    """A mapping that never parsed at `base` cannot be checked against the
    tables it used to match there -- refusing outright would stall sync on
    history no edit can fix, so it is logged and treated as if it matched
    nothing (§14 A1's stated skip). Loguru doesn't feed pytest's `caplog`
    without a bridge (see test_embed_sweep.py), so this test adds its own
    sink for the duration of the call."""
    from loguru import logger

    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    maps, _ = _patch_table_sources(monkeypatch, repo)
    _add_table(st_dir, "banking", "accounts")
    maps.mkdir(parents=True)
    (maps / "accounts.yaml").write_text("table: [\n")
    _commit_all(repo, "base: a mapping that never parsed")
    base = vs.head_sha(repo)
    (maps / "accounts.yaml").unlink()
    _commit_all(repo, "delete the broken mapping")

    messages: list[str] = []
    sink_id = logger.add(lambda message: messages.append(message.record["message"]), level="WARNING")
    try:
        plan = _classify(repo, base)
    finally:
        logger.remove(sink_id)

    assert plan.regenerate_tables == []
    assert plan.retract == []
    assert any("does not parse" in m for m in messages)


def test_classify_diff_raises_on_a_pre_existing_broken_mapping_when_a_schema_changes(repo, monkeypatch):
    """`_mappings_at_head`'s full listing of every mapping at `head` -- not just
    the ones the diff touched -- must also fail loudly on one that doesn't
    parse; unwrapped, that call raised a bare `MappingError` without the
    "(at <sha>)" suffix every other broken-mapping report carries."""
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    maps, schemas = _patch_table_sources(monkeypatch, repo)
    _add_table(st_dir, "banking", "accounts")
    maps.mkdir(parents=True)
    (maps / "broken.yaml").write_text("table: [\n")
    schemas.mkdir(parents=True)
    (schemas / "banking_schema.yaml").write_text("entity_types: {}\n")
    _commit_all(repo, "base: table + already-broken mapping + schema")
    base = vs.head_sha(repo)
    (schemas / "banking_schema.yaml").write_text("entity_types:\n  ACCOUNT: {kind: recurrent}\n")
    _commit_all(repo, "edit schema only -- the broken mapping is untouched")

    with pytest.raises(
        vs.VaultSyncError, match=re.compile(r"broken\.yaml.*\(at [0-9a-f]{12}\)", re.DOTALL)
    ):
        _classify(repo, base)


def test_sync_raises_no_schema_when_a_mapped_tables_schema_is_deleted(repo, monkeypatch):
    """A mapping still covers the table at `head`, but its domain's schema
    was deleted -- `load_schema` returns `{}`, and `sync()` must refuse
    rather than project without one, leaving the cursor untouched."""
    _patch_kg_dir(monkeypatch, repo)
    st_dir, maps, schemas, base = _mapped_tables_base(repo, monkeypatch, tables=("accounts",))
    schemas.mkdir(parents=True, exist_ok=True)
    (schemas / "banking_schema.yaml").write_text("entity_types:\n  ACCOUNT: {kind: recurrent}\n")
    _commit_all(repo, "add the schema")
    synced_base = vs.head_sha(repo)
    (schemas / "banking_schema.yaml").unlink()
    _commit_all(repo, "delete the schema -- the mapping still covers accounts")

    from artmind.vault import VaultLayout, read_state, write_state

    write_state(VaultLayout(repo), {"last_synced_commit": synced_base})

    from artmind.structured import registry as structured_registry

    monkeypatch.setattr(
        "artmind.structured.text_export.import_structured_text",
        lambda *a, **k: {"tables_loaded": 1},
    )
    monkeypatch.setattr(
        structured_registry, "get_table",
        lambda table_name, domain=None: {"id": 1, "domain": "banking", "table_name": "accounts"},
    )
    _patch_ingest_and_projection(monkeypatch)

    with pytest.raises(vs.VaultSyncError, match="no schema"):
        vs.sync(repo)

    assert read_state(VaultLayout(repo))["last_synced_commit"] == synced_base


def test_sync_restores_but_never_projects_when_csv_changes_and_mapping_is_removed(repo, monkeypatch):
    """The CSV change makes track B want to regenerate the table (restore to
    DuckDB); the mapping's removal makes the same table's old projection
    retracted from the graph. Both fire in one run, on the same table --
    `classify_diff`'s docstring now says so -- and it must never be
    projected with a mapping that no longer names it."""
    _patch_kg_dir(monkeypatch, repo)
    st_dir, maps, _, base = _mapped_tables_base(repo, monkeypatch, tables=("accounts",))
    (st_dir / "banking" / "accounts.csv").write_text("id\n1\n2\n")
    (maps / "accounts.yaml").unlink()
    _commit_all(repo, "csv changed, mapping removed, in the same commit")

    from artmind.vault import VaultLayout, write_state

    write_state(VaultLayout(repo), {"last_synced_commit": base})

    import artmind.table2graph as t2g
    from artmind.structured import registry as structured_registry

    seen_import: list = []
    monkeypatch.setattr(
        "artmind.structured.text_export.import_structured_text",
        lambda scratch_dir, tables: seen_import.append(tables) or {"tables_loaded": 1},
    )
    monkeypatch.setattr(
        structured_registry, "get_table",
        lambda table_name, domain=None: {"id": 1, "domain": "banking", "table_name": "accounts"},
    )
    monkeypatch.setattr(
        t2g, "table_to_graph",
        lambda *a, **k: pytest.fail("a table no mapping names any more is never projected"),
    )
    calls = _patch_ingest_and_projection(
        monkeypatch, retract_results={"table:banking:accounts": {"affected_keys": []}}
    )

    vs.sync(repo)

    assert seen_import == [[("banking", "accounts")]]
    assert calls["retract_document"] == [("table:banking:accounts", "banking")]


# ── per-store bookmarks (spec 2026-09-26 §6 A2) ───────────────────────────────


def _patch_track_b(monkeypatch):
    """Track B's seams: records which tables were restored into DuckDB and
    which were projected into the graph, with what."""
    import artmind.table2graph as t2g
    from artmind.structured import registry as structured_registry

    calls = {"import": [], "table_to_graph": [], "catalogue": []}
    monkeypatch.setattr(
        "artmind.structured.text_export.import_structured_text",
        lambda *a, **k: calls["import"].append(list(k.get("tables"))) or {"tables_loaded": 1},
    )
    # The catalogue subgraph is re-projected from the registry after a
    # restore; never let a test reach a real Neo4j for it.
    monkeypatch.setattr(
        "artmind.structured.catalogue.project_catalogue",
        lambda domain: calls["catalogue"].append(domain) or {"tables": 1, "columns": 1, "mappings": 0},
    )
    monkeypatch.setattr(
        structured_registry, "get_table",
        lambda table_name, domain=None: {"id": 1, "domain": domain, "table_name": table_name},
    )
    monkeypatch.setattr(t2g, "find_mappings", lambda table_name, domain, mappings_dir=None: [object()])
    monkeypatch.setattr("artmind.temporal.load_schema", lambda domain, schemas_dir=None: {"name": domain})
    monkeypatch.setattr(
        t2g, "table_to_graph",
        lambda row, mapping, **k: calls["table_to_graph"].append(row["table_name"]) or {"commit": {"deferred_keys": []}},
    )
    return calls


def _three_commits(repo, monkeypatch):
    """c1: doc1. c2: doc2 + accounts table. c3: doc3 + loans table."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    shas = []
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _commit_all(repo, "c1")
    shas.append(vs.head_sha(repo))
    _write_doc_folder(kg_dir, "banking", "doc2", "docid-2")
    _add_table(st_dir, "banking", "accounts")
    _commit_all(repo, "c2")
    shas.append(vs.head_sha(repo))
    _write_doc_folder(kg_dir, "banking", "doc3", "docid-3")
    _add_table(st_dir, "banking", "loans")
    _commit_all(repo, "c3")
    shas.append(vs.head_sha(repo))
    return shas


def test_a_sync_with_nothing_new_does_not_rewrite_the_bookmarks(repo, monkeypatch, graph):
    """base == head and both bookmarks already there: writing the graph
    bookmark again would only churn `applied_at` on every sync."""
    _, _, c3 = _three_commits(repo, monkeypatch)
    _synced_at(repo, graph, c3, c3)
    _patch_ingest_and_projection(monkeypatch)
    from artmind import vault

    state_writes = []
    real_write_state = vault.write_state
    monkeypatch.setattr(vault, "write_state", lambda *a, **k: state_writes.append((a, k)) or real_write_state(*a, **k))

    result = vs.sync(repo)

    assert graph.bookmark_writes == []
    assert state_writes == []
    assert (result["graph_bookmark"], result["structured_bookmark"]) == (c3, c3)


def test_a_sync_that_advances_writes_the_graph_bookmark(repo, monkeypatch, graph):
    c1, _, c3 = _three_commits(repo, monkeypatch)
    _synced_at(repo, graph, c1, c1)
    graph.bookmark_writes.clear()
    _patch_ingest_and_projection(monkeypatch)
    _patch_track_b(monkeypatch)

    vs.sync(repo)

    assert graph.bookmark_writes == [(VAULT_ID, c3)]
    assert _bookmarks(repo) == (c3, c3)


def test_the_legacy_cursor_seeds_both_bookmarks_then_is_retired(repo, monkeypatch, graph):
    c1, _, c3 = _three_commits(repo, monkeypatch)
    from artmind.vault import VaultLayout, read_state, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": c1})
    calls = _patch_ingest_and_projection(monkeypatch)
    track_b = _patch_track_b(monkeypatch)

    result = vs.sync(repo)

    assert result["bases"] == {"graph": c1, "structured": c1}
    assert sorted(Path(p).name for p, _ in calls["write_to_neo4j"]) == ["doc2", "doc3"]
    assert track_b["import"] == [[("banking", "accounts"), ("banking", "loans")]]
    assert _bookmarks(repo) == (c3, c3)
    assert "last_synced_commit" not in read_state(VaultLayout(repo))


def test_the_graphs_own_bookmark_wins_over_a_differing_legacy_cursor(repo, monkeypatch, graph):
    """Shared AuraDB: the other machine already applied up to c2, and wrote
    that into the graph. This machine's legacy cursor says c1 -- right for
    its own DuckDB, too old for the shared graph."""
    c1, c2, c3 = _three_commits(repo, monkeypatch)
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": c1})
    graph.bookmarks[VAULT_ID] = c2
    calls = _patch_ingest_and_projection(monkeypatch)
    track_b = _patch_track_b(monkeypatch)

    result = vs.sync(repo)

    assert result["bases"] == {"graph": c2, "structured": c1}
    assert [Path(p).name for p, _ in calls["write_to_neo4j"]] == ["doc3"]
    assert track_b["table_to_graph"] == ["loans"], "only the graph's own range is projected"
    assert track_b["import"] == [[("banking", "loans"), ("banking", "accounts")]], (
        "DuckDB also restores what its own, older range covers"
    )
    assert _bookmarks(repo) == (c3, c3)


def test_a_graph_ahead_of_the_structured_store_replays_nothing_into_the_graph(repo, monkeypatch, graph):
    c1, _, c3 = _three_commits(repo, monkeypatch)
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_structured_commit": c1})
    graph.bookmarks[VAULT_ID] = c3
    calls = _patch_ingest_and_projection(monkeypatch)
    track_b = _patch_track_b(monkeypatch)

    vs.sync(repo)

    assert calls["write_to_neo4j"] == []
    assert track_b["table_to_graph"] == []
    assert track_b["import"] == [[("banking", "accounts"), ("banking", "loans")]]
    assert _bookmarks(repo) == (c3, c3)


def test_equal_bases_classify_the_structured_tables_once(repo, monkeypatch, graph):
    """Per-store ranges must not re-read git when both stores start from the
    same commit (the common case)."""
    c1, c2, _ = _three_commits(repo, monkeypatch)
    from artmind.vault import VaultLayout, write_state
    _patch_ingest_and_projection(monkeypatch)
    _patch_track_b(monkeypatch)
    real = vs._classify_structured_text_diff
    seen = []
    monkeypatch.setattr(vs, "_classify_structured_text_diff", lambda v, b, h, d: seen.append(b) or real(v, b, h, d))

    write_state(VaultLayout(repo), {"last_structured_commit": c1})
    graph.bookmarks[VAULT_ID] = c1
    vs.sync(repo, dry_run=True)
    assert seen == [c1]

    seen.clear()
    graph.bookmarks[VAULT_ID] = c2
    vs.sync(repo, dry_run=True)
    assert seen == [c2, c1]


def test_a_missing_structured_bookmark_is_refused_and_names_the_store(repo, monkeypatch, graph):
    c1, _, _ = _three_commits(repo, monkeypatch)
    graph.bookmarks[VAULT_ID] = c1
    calls = _patch_ingest_and_projection(monkeypatch)

    with pytest.raises(vs.VaultSyncError, match=r"no structured bookmark.*--store structured"):
        vs.sync(repo)

    assert calls["write_to_neo4j"] == []
    assert graph.bookmarks == {VAULT_ID: c1}


def test_store_structured_bootstraps_duckdb_alone_without_touching_the_graph(repo, monkeypatch, graph):
    _, _, c3 = _three_commits(repo, monkeypatch)
    calls = _patch_ingest_and_projection(monkeypatch)
    track_b = _patch_track_b(monkeypatch)

    def _no_graph(*a, **k):
        raise AssertionError("a structured-only run must never read the graph")

    from artmind import sync_state
    monkeypatch.setattr(sync_state, "read_graph_bookmark", _no_graph)

    result = vs.sync(repo, store="structured", bootstrap_empty=True)

    assert result["stores"] == ["structured"]
    assert track_b["import"] == [[("banking", "accounts"), ("banking", "loans")]]
    assert track_b["table_to_graph"] == []
    assert calls["write_to_neo4j"] == []
    assert graph.bookmarks == {}
    from artmind.vault import VaultLayout, read_state
    assert read_state(VaultLayout(repo)) == {"last_structured_commit": c3}


def test_store_graph_bootstrap_synced_stamps_only_the_graph(repo, monkeypatch, graph):
    _, _, c3 = _three_commits(repo, monkeypatch)

    result = vs.sync(repo, store="graph", bootstrap_synced=True)

    assert result.pop("effect")["changes"] == []
    assert result == {"bootstrap": "synced", "stores": ["graph"], "graph_bookmark": c3}
    assert _bookmarks(repo) == (c3, None)


def test_the_legacy_cursor_survives_until_both_stores_have_their_own(repo, monkeypatch, graph):
    c1, _, c3 = _three_commits(repo, monkeypatch)
    from artmind.vault import VaultLayout, read_state, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": c1})
    _patch_ingest_and_projection(monkeypatch)
    _patch_track_b(monkeypatch)

    vs.sync(repo, store="structured")

    assert read_state(VaultLayout(repo)) == {"last_synced_commit": c1, "last_structured_commit": c3}
    vs.sync(repo, store="graph")
    assert read_state(VaultLayout(repo)) == {"last_structured_commit": c3}
    assert _bookmarks(repo) == (c3, c3)


def test_the_legacy_cursor_survives_until_both_stores_have_their_own_graph_first(repo, monkeypatch, graph):
    """Mirror of the test above with the orderings swapped -- graph bootstraps
    first (e.g. right after `session initiate`, which only sets the graph
    bookmark), then structured. `read_bookmarks` only queries the graph
    `if "graph" in stores`, so the second (structured-only) run never reads
    the graph's bookmark itself -- it must still see that the graph already
    has one, and retire the legacy cursor, rather than mistaking "didn't
    check" for "doesn't exist"."""
    c1, _, c3 = _three_commits(repo, monkeypatch)
    from artmind.vault import VaultLayout, read_state, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": c1})
    _patch_ingest_and_projection(monkeypatch)
    _patch_track_b(monkeypatch)

    vs.sync(repo, store="graph")

    assert read_state(VaultLayout(repo)) == {"last_synced_commit": c1}
    assert _bookmarks(repo) == (c3, None)

    vs.sync(repo, store="structured")

    assert read_state(VaultLayout(repo)) == {"last_structured_commit": c3}, (
        "both stores now have their own bookmark -- the legacy cursor must be retired "
        "even though this run never itself read the graph bookmark"
    )
    assert _bookmarks(repo) == (c3, c3)


def test_a_graph_bookmark_this_clone_has_not_pulled_is_refused(repo, monkeypatch, graph):
    """The other machine sharing the graph applied a commit this clone does
    not have. Diffing from it would retract that machine's documents."""
    c1, _, _ = _three_commits(repo, monkeypatch)
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_structured_commit": c1})
    graph.bookmarks[VAULT_ID] = "0123456789abcdef0123456789abcdef01234567"
    calls = _patch_ingest_and_projection(monkeypatch)

    with pytest.raises(vs.VaultSyncError, match="not a commit in this clone.*pull"):
        vs.sync(repo)

    assert calls["write_to_neo4j"] == [] and calls["retract_document"] == []


def test_a_graph_bookmark_ahead_of_head_is_refused(repo, monkeypatch, graph):
    c1, c2, c3 = _three_commits(repo, monkeypatch)
    graph.bookmarks[VAULT_ID] = c3
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_structured_commit": c1})
    subprocess.run(["git", "checkout", "-q", "-b", "behind", c2], cwd=repo, check=True)
    calls = _patch_ingest_and_projection(monkeypatch)

    with pytest.raises(vs.VaultSyncError, match="not an ancestor of HEAD"):
        vs.sync(repo)

    assert calls["retract_document"] == [], "doc3 must not be retracted from the shared graph"
    assert graph.bookmarks == {VAULT_ID: c3}


def test_the_not_an_ancestor_refusal_names_both_bootstrap_flags(repo, monkeypatch, graph):
    """Pulling only fixes an unpulled bookmark. A history rewrite leaves
    nothing to pull, so the message must also say how to recover without one --
    otherwise a user stuck here has no way forward."""
    c1, c2, c3 = _three_commits(repo, monkeypatch)
    graph.bookmarks[VAULT_ID] = c3
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_structured_commit": c1})
    subprocess.run(["git", "checkout", "-q", "-b", "behind", c2], cwd=repo, check=True)
    _patch_ingest_and_projection(monkeypatch)

    with pytest.raises(vs.VaultSyncError, match=r"--store graph --bootstrapSynced.*--store graph --bootstrapEmpty"):
        vs.sync(repo)


def test_the_graph_not_a_commit_refusal_also_names_both_bootstrap_flags(repo, monkeypatch, graph):
    """A shared graph's bookmark is not a commit here when this clone has not
    pulled it yet -- OR when it was rewritten away (a force-push) before this
    clone ever fetched it, which no pull can fix. The final review's
    multi-clone probe hit exactly that on a fresh clone: the message said
    only "pull", leaving no way forward."""
    c1, _, _ = _three_commits(repo, monkeypatch)
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_structured_commit": c1})
    graph.bookmarks[VAULT_ID] = "0123456789abcdef0123456789abcdef01234567"
    _patch_ingest_and_projection(monkeypatch)

    with pytest.raises(
        vs.VaultSyncError,
        match=r"not a commit in this clone.*pull.*--store graph --bootstrapSynced.*--store graph --bootstrapEmpty",
    ):
        vs.sync(repo)


def test_a_vault_without_a_vault_id_is_told_to_run_init(repo, monkeypatch):
    _three_commits(repo, monkeypatch)
    (repo / ".artmind" / "vault.yaml").write_text("ingest:\n  trigger: manual\n")

    with pytest.raises(vs.VaultSyncError, match="no vault_id.*artmind init"):
        vs.sync(repo, bootstrap_empty=True)


def test_a_failed_run_leaves_both_bookmarks_and_the_legacy_cursor_alone(repo, monkeypatch, graph):
    c1, _, _ = _three_commits(repo, monkeypatch)
    from artmind.vault import VaultLayout, read_state, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": c1})
    _patch_track_b(monkeypatch)
    import artmind.ingest as ing
    monkeypatch.setattr(ing, "_write_to_neo4j", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))

    with pytest.raises(RuntimeError, match="boom"):
        vs.sync(repo)

    assert graph.bookmarks == {}
    assert read_state(VaultLayout(repo)) == {"last_synced_commit": c1}


# ── fingerprints make a shared graph cheap (spec 2026-09-26 §6 A3) ───────────


def _fp(folder):
    from artmind.sync_state import folder_fingerprint
    return folder_fingerprint(folder)


def test_a_folder_whose_fingerprint_the_graph_already_has_is_not_replayed(repo, monkeypatch, graph):
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _write_doc_folder(kg_dir, "banking", "doc2", "docid-2")
    _commit_all(repo, "add two docs")
    graph.fingerprints["docid-1"] = _fp(kg_dir / "banking" / "doc1")
    calls = _patch_ingest_and_projection(monkeypatch)

    result = vs.sync(repo, bootstrap_empty=True)

    assert [Path(p).name for p, _ in calls["write_to_neo4j"]] == ["doc2"]
    assert (result["replayed"], result["unchanged"]) == (1, 1)
    assert graph.fingerprint_reads == [["docid-1", "docid-2"]], "one Cypher read for the whole plan"
    assert _bookmarks(repo) == (vs.head_sha(repo), vs.head_sha(repo))


def test_a_different_or_missing_fingerprint_is_replayed(repo, monkeypatch, graph):
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _write_doc_folder(kg_dir, "banking", "doc2", "docid-2")
    _commit_all(repo, "add two docs")
    graph.fingerprints["docid-1"] = "0" * 64
    graph.fingerprints["docid-2"] = None  # committed before fingerprints existed
    calls = _patch_ingest_and_projection(monkeypatch)

    vs.sync(repo, bootstrap_empty=True)

    assert sorted(Path(p).name for p, _ in calls["write_to_neo4j"]) == ["doc1", "doc2"]


def test_the_committed_bytes_are_compared_not_the_working_tree(repo, monkeypatch, graph):
    """The graph holds what ingest wrote; the commit holds the same bytes.
    An uncommitted edit on disk must neither cause a replay nor mask one."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    folder = kg_dir / "banking" / "doc1"
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _commit_all(repo, "add doc1")
    graph.fingerprints["docid-1"] = _fp(folder)
    (folder / "observations.json").write_text('[{"v": "uncommitted"}]')
    calls = _patch_ingest_and_projection(monkeypatch)

    vs.sync(repo, bootstrap_empty=True, dry_run=False)

    assert calls["write_to_neo4j"] == []


def test_a_dry_run_reports_unchanged_folders(repo, monkeypatch, graph):
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _commit_all(repo, "add doc1")
    graph.fingerprints["docid-1"] = _fp(kg_dir / "banking" / "doc1")

    result = vs.sync(repo, bootstrap_empty=True, dry_run=True)

    assert (result["replay"], result["unchanged"]) == (0, 1)


def test_nothing_to_replay_reads_no_fingerprints(repo, monkeypatch, graph):
    _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    (repo / "note.md").write_text("x")
    _commit_all(repo, "a note")
    _patch_ingest_and_projection(monkeypatch)

    vs.sync(repo, bootstrap_empty=True)

    assert graph.fingerprint_reads == []


def test_shared_graph_ingest_on_one_machine_is_a_no_op_apply_on_the_other(repo, monkeypatch, graph):
    """Spec 2026-09-26 §11 "Bookmarks": machine A ingests (its real commit
    path records the fingerprint), Obsidian Git commits the folder, machine B
    -- same graph -- applies nothing and just advances the bookmark."""
    from contextlib import contextmanager

    import artmind.graph_query as graph_query
    import artmind.ingest as ing

    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    folder = kg_dir / "banking" / "doc1"
    folder.mkdir(parents=True)
    (folder / "document.json").write_text('{"id": "docid-1", "name": "a.md"}')
    (folder / "observations.json").write_text('[{"id": "o1", "key": "Acme|ORG|banking"}]')
    (folder / "chunks.json").write_text("[]")
    (folder / "relationships.json").write_text("[]")

    sent = []

    class _Session:
        def run(self, cypher, **params):
            if "SET d.fingerprint" in cypher:
                sent.append(params)
            return type("R", (), {"single": lambda s: None, "data": lambda s: [], "consume": lambda s: None})()

        def execute_write(self, fn, *a, **k):
            return fn(self, *a, **k)

    @contextmanager
    def _fake(*a, **k):
        yield _Session()

    monkeypatch.setattr(graph_query, "neo4j_session", _fake)
    monkeypatch.setattr(ing, "_ensure_neo4j_schema", lambda *a, **k: None)
    ing._write_to_neo4j(folder, "banking", defer_rebuild=True)   # machine A's ingest
    graph.fingerprints[sent[0]["doc_id"]] = sent[0]["fingerprint"]
    _commit_all(repo, "Obsidian Git auto-commit")

    calls = _patch_ingest_and_projection(monkeypatch)
    result = vs.sync(repo, bootstrap_empty=True)             # machine B's apply

    assert calls["write_to_neo4j"] == []
    assert result["unchanged"] == 1
    assert graph.bookmarks[VAULT_ID] == vs.head_sha(repo)


def test_committed_fingerprints_handles_a_folder_missing_one_fingerprinted_file(repo, monkeypatch, graph):
    """A folder that never got one of the four `FINGERPRINTED_FILES` (e.g.
    ingest wrote no relationships for a document with none) must fingerprint
    at `head` exactly the way `folder_fingerprint` fingerprints an on-disk
    folder with that same file absent -- and `drop_unchanged` must still
    skip it once the graph carries that fingerprint. Every other test here
    uses `_write_doc_folder`'s default `extra_files`, which always writes
    all four files, so this is the only coverage of a genuinely partial
    committed folder."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1", extra_files=("chunks.json",))
    _commit_all(repo, "add doc1, relationships.json never written")
    head = vs.head_sha(repo)
    folder = kg_dir / "banking" / "doc1"
    assert not (folder / "relationships.json").exists()

    committed = vs.committed_fingerprints(repo, head, [("banking", "doc1")])

    assert committed == {("banking", "doc1"): ("docid-1", _fp(folder))}

    graph.fingerprints["docid-1"] = _fp(folder)
    plan = vs.SyncPlan(base=vs.EMPTY_TREE_SHA, head=head, replay_docs=[("banking", "doc1")])

    unchanged = vs.drop_unchanged(repo, plan)

    assert unchanged == [("banking", "doc1")]
    assert plan.replay_docs == []


def test_committed_fingerprints_resolves_both_folders_sharing_a_deduped_blob(repo, monkeypatch):
    """`_cat_blobs` dedupes the oid list (`list(dict.fromkeys(oids))`) before
    the one `git cat-file --batch` call, then looks each folder's files back
    up by oid. Two folders here share identical bytes -- and so one git blob
    oid -- in `observations.json`, `chunks.json` and `relationships.json`
    (only `document.json` differs, carrying each folder's own id); confirm
    `committed_fingerprints` still resolves the correct, distinct fingerprint
    for BOTH folders rather than mixing them up or dropping one."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _write_doc_folder(kg_dir, "banking", "doc2", "docid-2")
    _commit_all(repo, "add two docs sharing identical observations/chunks/relationships blobs")
    head = vs.head_sha(repo)

    # Confirm the premise: the two folders' observations.json really do share one oid.
    def _blob_oid(docdir, name):
        return subprocess.run(
            ["git", "rev-parse", f"{head}:.artmind/data/kg/banking/{docdir}/{name}"],
            cwd=repo, capture_output=True, text=True, check=True,
        ).stdout.strip()

    oid1, oid2 = _blob_oid("doc1", "observations.json"), _blob_oid("doc2", "observations.json")
    assert oid1 == oid2 and oid1

    committed = vs.committed_fingerprints(repo, head, [("banking", "doc1"), ("banking", "doc2")])

    assert committed == {
        ("banking", "doc1"): ("docid-1", _fp(kg_dir / "banking" / "doc1")),
        ("banking", "doc2"): ("docid-2", _fp(kg_dir / "banking" / "doc2")),
    }
    assert committed[("banking", "doc1")][1] != committed[("banking", "doc2")][1]


# ── staleness: pending work and the warning line (spec 2026-09-26 §6 A4) ─────


def _synced_at(repo, graph, graph_commit, structured_commit):
    from artmind.vault import VaultLayout, write_state
    graph.bookmarks[VAULT_ID] = graph_commit
    write_state(VaultLayout(repo), {"last_structured_commit": structured_commit})


def test_no_warning_and_no_graph_read_on_a_machine_that_never_synced(repo, monkeypatch, graph):
    _three_commits(repo, monkeypatch)
    from artmind import sync_state

    def _no_graph(*a, **k):
        raise AssertionError("must not touch the graph")

    monkeypatch.setattr(sync_state, "read_graph_bookmark", _no_graph)

    assert vs.query_staleness_warning(repo) is None


def test_no_warning_and_no_fingerprint_read_when_both_bookmarks_are_head(repo, monkeypatch, graph):
    _, _, c3 = _three_commits(repo, monkeypatch)
    _synced_at(repo, graph, c3, c3)

    assert vs.query_staleness_warning(repo) is None
    assert graph.fingerprint_reads == []


def test_the_warning_counts_only_documents_the_graph_lacks(repo, monkeypatch, graph):
    c1, _, _ = _three_commits(repo, monkeypatch)
    _synced_at(repo, graph, c1, c1)
    import paths
    graph.fingerprints["docid-2"] = _fp(paths.KG_DIR / "banking" / "doc2")

    message = vs.query_staleness_warning(repo)

    assert message == "artmind: graph is 1 docs / 2 tables behind the vault — run `artmind vault sync`"
    assert graph.fingerprint_reads == [["docid-2", "docid-3"]], "one Cypher read"


def test_a_structured_store_behind_alone_is_named(repo, monkeypatch, graph):
    c1, _, c3 = _three_commits(repo, monkeypatch)
    _synced_at(repo, graph, c3, c1)

    assert vs.query_staleness_warning(repo) == (
        "artmind: structured store is 2 tables behind the vault — run `artmind vault sync`"
    )


def test_a_removal_counts_only_while_the_graph_still_has_the_document(repo, monkeypatch, graph):
    import shutil

    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _commit_all(repo, "add doc1")
    base = vs.head_sha(repo)
    shutil.rmtree(kg_dir / "banking" / "doc1")
    _commit_all(repo, "remove doc1")
    _synced_at(repo, graph, base, vs.head_sha(repo))

    graph.fingerprints["docid-1"] = "whatever"
    assert vs.query_staleness_warning(repo) == (
        "artmind: graph is 1 docs / 0 tables behind the vault — run `artmind vault sync`"
    )
    del graph.fingerprints["docid-1"]   # the other machine already retracted it
    assert vs.query_staleness_warning(repo) is None


def test_a_bookmark_outside_this_clones_history_says_pull(repo, monkeypatch, graph):
    _, _, c3 = _three_commits(repo, monkeypatch)
    _synced_at(repo, graph, "0123456789abcdef0123456789abcdef01234567", c3)

    assert "let Obsidian Git pull" in vs.query_staleness_warning(repo)


def test_no_warning_without_git(tmp_path, graph):
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(tmp_path), {"last_structured_commit": "abc"})

    assert vs.query_staleness_warning(tmp_path) is None


def test_pending_work_reports_each_store(repo, monkeypatch, graph):
    c1, c2, c3 = _three_commits(repo, monkeypatch)
    marks = vs.Bookmarks(graph=c2, structured=c1)

    pending = vs.pending_work(repo, c3, marks)

    assert pending["graph"]["state"] == "behind"
    assert (pending["graph"]["docs"], pending["graph"]["tables"]) == (1, [("banking", "loans")])
    assert pending["structured"]["tables"] == [("banking", "accounts"), ("banking", "loans")]


def test_pending_work_reports_current_when_a_stores_bookmark_is_already_head(repo, monkeypatch, graph):
    """Pins the `current` state string directly against `pending_work`,
    rather than only via `query_staleness_warning`'s early bail-out (which
    never calls `pending_work` at all when both bookmarks equal HEAD)."""
    _, _, c3 = _three_commits(repo, monkeypatch)
    marks = vs.Bookmarks(graph=c3, structured=c3)

    pending = vs.pending_work(repo, c3, marks)

    assert pending["graph"] == {
        "bookmark": c3, "state": "current", "docs": 0, "tables": [], "curation": 0, "same_as_groups": 0, "detail": None,
    }
    assert pending["structured"] == {
        "bookmark": c3, "state": "current", "docs": 0, "tables": [], "curation": 0, "same_as_groups": 0, "detail": None,
    }


def test_pending_work_reports_no_bookmark_when_a_store_has_never_synced(repo, monkeypatch, graph):
    """Pins the `no_bookmark` state string directly against `pending_work`,
    rather than only via `query_staleness_warning`'s early bail-out (which
    never calls `pending_work` when neither `STRUCTURED_BOOKMARK_KEY` nor
    `LEGACY_CURSOR_KEY` is present in `state.json`)."""
    _, _, c3 = _three_commits(repo, monkeypatch)
    marks = vs.Bookmarks(graph=None, structured=None)

    pending = vs.pending_work(repo, c3, marks)

    assert pending["graph"] == {
        "bookmark": None, "state": "no_bookmark", "docs": 0, "tables": [], "curation": 0, "same_as_groups": 0, "detail": None,
    }
    assert pending["structured"] == {
        "bookmark": None, "state": "no_bookmark", "docs": 0, "tables": [], "curation": 0, "same_as_groups": 0, "detail": None,
    }


def test_pending_work_reports_an_unclassifiable_range_instead_of_raising(repo, monkeypatch, graph):
    c1, _, c3 = _three_commits(repo, monkeypatch)
    _synced_at(repo, graph, c1, c1)

    def _broken(*a, **k):
        raise vs.VaultSyncError("mappings/x.yaml: invalid YAML (at abc)")

    monkeypatch.setattr(vs, "classify_diff", _broken)

    pending = vs.pending_work(repo, c3, vs.read_bookmarks(repo, vault_id=VAULT_ID))

    assert pending["graph"]["state"] == "error"
    assert "invalid YAML" in pending["graph"]["detail"]
    # The structured store also has pending tables here, but a store that
    # cannot even be classified must be surfaced ahead of the docs/tables
    # aggregation -- otherwise `vault sync` refusing outright looks, from
    # this message alone, like ordinary catch-up work.
    assert vs.staleness_message(pending) == (
        "artmind: the graph store's sync would fail -- mappings/x.yaml: invalid YAML (at abc) -- "
        "fix it, then run `artmind vault sync`"
    )


def test_staleness_message_names_an_erroring_store_even_when_the_other_is_current(repo, monkeypatch, graph):
    """Reproduces the silent-failure bug: the graph store is unclassifiable
    (`state == "error"`) while the structured store is fully caught up
    (`state == "current"`, no docs/tables). The generic docs/tables
    aggregation sees nothing pending from either store and used to return
    `None` -- complete silence on a range that would make `vault sync`
    itself refuse. `staleness_message` must surface the erroring store
    explicitly, the same way it already does for `not_ancestor`."""
    c1, _, c3 = _three_commits(repo, monkeypatch)
    _synced_at(repo, graph, c1, c3)  # graph behind at c1; structured caught up at head

    def _broken(*a, **k):
        raise vs.VaultSyncError("mappings/x.yaml: invalid YAML (at abc)")

    monkeypatch.setattr(vs, "classify_diff", _broken)

    pending = vs.pending_work(repo, c3, vs.read_bookmarks(repo, vault_id=VAULT_ID))

    assert pending["graph"]["state"] == "error"
    assert pending["structured"]["state"] == "current"

    message = vs.staleness_message(pending)

    assert message is not None
    assert "graph" in message
    assert "invalid YAML" in message


def _current(bookmark):
    return {"bookmark": bookmark, "state": "current", "docs": 0, "tables": [], "detail": None}


def _erroring(bookmark, detail):
    return {"bookmark": bookmark, "state": "error", "docs": 0, "tables": [], "detail": detail}


def test_staleness_message_collapses_a_multiline_detail_to_one_stderr_line():
    """`pending_work`'s docstring calls this "the one advisory line for
    stderr" -- but a broken table mapping's YAML produces a genuinely
    multi-line `str(e)` from PyYAML (header line, then
    `in "...", line N, column M:`, then a source snippet, then a `^` caret
    line). Splicing that verbatim into the message breaks the single-line
    contract. `staleness_message` must collapse it to one line."""
    multiline_detail = (
        'mapping values are not allowed here\n'
        '  in "<unicode string>", line 1, column 5:\n'
        '    a: b: c\n'
        '        ^'
    )
    pending = {
        "graph": _erroring("abc123456789", multiline_detail),
        "structured": _current("abc123456789"),
    }

    message = vs.staleness_message(pending)

    assert message is not None
    assert "\n" not in message
    assert message == (
        "artmind: the graph store's sync would fail -- "
        "mapping values are not allowed here in \"<unicode string>\", line 1, column 5: a: b: c ^ -- "
        "fix it, then run `artmind vault sync`"
    )


def test_staleness_message_names_both_stores_when_both_error():
    """Extends the single-store-error coverage above to the "both stores
    error" branch: names are joined with "and", details with "; ", each
    detail collapsed to one line -- pinned here so a future regression
    (swapped separator, wrong pluralization) is caught."""
    pending = {
        "graph": _erroring("abc123", "mappings/loans.yaml: invalid YAML (at abc)"),
        "structured": _erroring("def456", "mappings/accounts.yaml: invalid YAML (at def)"),
    }

    message = vs.staleness_message(pending)

    assert message == (
        "artmind: the graph and structured stores' sync would fail -- "
        "graph: mappings/loans.yaml: invalid YAML (at abc); "
        "structured: mappings/accounts.yaml: invalid YAML (at def) -- "
        "fix it, then run `artmind vault sync`"
    )


# ── `status_report`'s exception handling ──────────────────────────────────


def test_status_report_does_not_swallow_a_non_graph_exception_from_the_bookmark_read(repo, monkeypatch):
    """`status_report` relabels a genuinely unreachable graph as
    "graph unreachable" -- but it must NOT do that for an arbitrary bug
    elsewhere in the read path (an `AttributeError`/`TypeError` from a
    refactor). Catching bare `Exception` there would hide exactly the kind
    of defect a user running `vault status` to diagnose a problem is trying
    to find (CLAUDE.md's "Testing implications" #3)."""
    from artmind import sync_state

    def _broken(vault_id, *, timeout=None):
        raise AttributeError("'NoneType' object has no attribute 'run'")

    monkeypatch.setattr(sync_state, "read_graph_bookmark", _broken)

    with pytest.raises(AttributeError, match="has no attribute 'run'"):
        vs.status_report(repo)


def test_status_report_still_labels_a_real_neo4j_error_as_graph_unreachable(repo, monkeypatch):
    """The narrowed except clause must still catch what the graph-read path
    can legitimately raise: a real `neo4j.exceptions` error (not just the
    `OSError` a raw socket failure would raise)."""
    from neo4j.exceptions import ServiceUnavailable

    from artmind import sync_state

    def _unreachable(vault_id, *, timeout=None):
        raise ServiceUnavailable("Couldn't connect to localhost:7687")

    monkeypatch.setattr(sync_state, "read_graph_bookmark", _unreachable)

    report = vs.status_report(repo)

    assert report["graph_error"] is not None
    assert report["graph_error"].startswith("graph unreachable")
    assert "Couldn't connect" in report["graph_error"]
    assert list(report["stores"]) == ["structured"]


def test_status_report_git_failure_is_not_mislabeled_not_a_git_repository(repo, monkeypatch):
    """`operation_in_progress`/`unresolved_artmind_conflicts` both call
    `_git`, which raises `VaultSyncError` for ANY nonzero exit from ANY git
    subcommand -- not only "not a git repository". A lock-file failure (or a
    corrupted `.git`, or a permissions issue) must not be mislabeled with a
    guessed cause that isn't what actually happened."""
    def _locked(vault_dir):
        raise vs.VaultSyncError(
            "git diff --name-only -z --diff-filter=U -- .artmind failed: "
            "fatal: Unable to create '/repo/.git/index.lock': File exists."
        )

    monkeypatch.setattr(vs, "operation_in_progress", _locked)

    report = vs.status_report(repo)

    assert "not a git repository" not in report["graph_error"]
    assert "index.lock" in report["graph_error"]


def test_status_report_does_not_crash_when_the_graph_goes_unreachable_mid_check(repo, monkeypatch, graph):
    """The bookmark read (status_report's own guarded call) can succeed and
    the graph can still go unreachable by the time pending_work's later
    fingerprint read runs -- a real race, not hypothetical (found by the
    Plan B whole-range live probe). Unguarded, that broke status_report's
    documented "never raises for an unreachable graph" promise."""
    from neo4j.exceptions import ServiceUnavailable

    from artmind import sync_state

    c1, _, c3 = _three_commits(repo, monkeypatch)
    _synced_at(repo, graph, c1, c3)  # graph behind (reaches the fingerprint read); structured caught up

    def _unreachable(doc_ids, *, timeout=None):
        raise ServiceUnavailable("Couldn't connect to localhost:7687")

    monkeypatch.setattr(sync_state, "read_document_fingerprints", _unreachable)

    report = vs.status_report(repo)

    assert report["stores"]["graph"]["state"] == "error"
    assert "graph unreachable" in report["stores"]["graph"]["detail"]
    assert "Couldn't connect" in report["stores"]["graph"]["detail"]
    assert report["message"] == (
        "artmind: the graph store's sync would fail -- graph unreachable: "
        "Couldn't connect to localhost:7687 -- fix it, then run `artmind vault sync`"
    )


# ── track D: same_as.yaml edits (spec 2026-09-26 §7) ─────────────────────────


def _patch_same_as(monkeypatch, vault_dir):
    """Point `same_as.SAME_AS_PATH` inside the test vault, where a real
    vault keeps it (`.artmind/same_as.yaml`)."""
    from artmind import same_as

    path = vault_dir / ".artmind" / "same_as.yaml"
    monkeypatch.setattr(same_as, "SAME_AS_PATH", path)
    return path


def _write_groups(path, *groups):
    """`groups` as `(canonical, member, ...)` key strings, canonical first."""
    lines = ["groups:"]
    for group in groups:
        lines.append(f'  - canonical: "{group[0]}"')
        lines.append("    members:")
        lines.extend(f'      - "{member}"' for member in group)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _key(text):
    return tuple(text.split("|"))


_ACME = ("acme|ORG|banking", "acme corp|ORG|banking")
_FCA = ("fca|REGULATOR|banking", "financial conduct authority|REGULATOR|legal")


def _same_as_base(repo, monkeypatch, *groups):
    _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    path = _patch_same_as(monkeypatch, repo)
    _write_groups(path, *groups)
    (repo / "a.txt").write_text("x")
    _commit_all(repo, "base")
    return path, vs.head_sha(repo)


def test_classify_diff_rebuilds_the_keys_of_an_added_group(repo, monkeypatch):
    path, base = _same_as_base(repo, monkeypatch, _ACME)
    _write_groups(path, _ACME, _FCA)
    _commit_all(repo, "add fca group")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.same_as_keys == sorted(_key(k) for k in _FCA)
    assert plan.same_as_groups == 1


def test_classify_diff_rebuilds_the_keys_of_a_removed_group(repo, monkeypatch):
    path, base = _same_as_base(repo, monkeypatch, _ACME, _FCA)
    _write_groups(path, _FCA)
    _commit_all(repo, "drop acme group")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.same_as_keys == sorted(_key(k) for k in _ACME)


def test_classify_diff_rebuilds_both_versions_of_a_changed_group(repo, monkeypatch):
    path, base = _same_as_base(repo, monkeypatch, _ACME)
    _write_groups(path, ("acme|ORG|banking", "acme plc|ORG|banking"))
    _commit_all(repo, "acme corp out, acme plc in")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.same_as_keys == sorted(_key(k) for k in ("acme|ORG|banking", "acme corp|ORG|banking", "acme plc|ORG|banking"))
    assert plan.same_as_groups == 2, "the old version and the new version"


def test_classify_diff_ignores_reordered_members(repo, monkeypatch):
    path, base = _same_as_base(repo, monkeypatch, ("a|C|d", "b|C|d", "c|C|d"))
    _write_groups(path, ("a|C|d", "c|C|d", "b|C|d"))
    _commit_all(repo, "reorder members")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert (plan.same_as_keys, plan.same_as_groups) == ([], 0)


def test_a_new_canonical_is_a_changed_group(repo, monkeypatch):
    path, base = _same_as_base(repo, monkeypatch, _ACME)
    _write_groups(path, (_ACME[1], _ACME[0]))
    _commit_all(repo, "canonical flips")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.same_as_keys == sorted(_key(k) for k in _ACME)


def test_classify_diff_does_not_read_same_as_when_it_did_not_change(repo, monkeypatch):
    path, base = _same_as_base(repo, monkeypatch, _ACME)
    (repo / "a.txt").write_text("y")
    _commit_all(repo, "unrelated")
    shows = []
    real_show = vs._show
    monkeypatch.setattr(vs, "_show", lambda *a: shows.append(a) or real_show(*a))

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert (plan.same_as_keys, plan.same_as_groups) == ([], 0)
    assert shows == []


def test_bootstrap_empty_counts_every_committed_group_as_added(repo, monkeypatch):
    _same_as_base(repo, monkeypatch, _ACME, _FCA)

    plan = vs.classify_diff(repo, vs.EMPTY_TREE_SHA, vs.head_sha(repo))

    assert plan.same_as_keys == sorted(_key(k) for k in _ACME + _FCA)
    assert plan.same_as_groups == 2


def test_classify_diff_reads_same_as_from_git_not_the_working_tree(repo, monkeypatch):
    path, base = _same_as_base(repo, monkeypatch, _ACME)
    _write_groups(path, _ACME, _FCA)
    _commit_all(repo, "add fca")
    _write_groups(path, _ACME, _FCA, ("x|C|d", "y|C|d"))   # uncommitted

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.same_as_keys == sorted(_key(k) for k in _FCA)


def test_classify_diff_scopes_same_as_groups_by_any_members_domain(repo, monkeypatch):
    path, base = _same_as_base(repo, monkeypatch)
    _write_groups(path, _ACME, _FCA, ("x|C|legal", "y|C|legal"))
    _commit_all(repo, "three groups")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo), domains=["banking"])

    # _FCA spans banking and legal: in scope, and rebuilt whole.
    assert plan.same_as_keys == sorted(_key(k) for k in _ACME + _FCA)
    assert plan.same_as_groups == 2


def test_sync_rebuilds_exactly_the_changed_groups_keys_with_the_committed_groups(repo, monkeypatch):
    path, base = _same_as_base(repo, monkeypatch, _ACME)
    _write_groups(path, _ACME, _FCA)
    _commit_all(repo, "add fca")
    head = vs.head_sha(repo)
    _write_groups(path, ("x|C|d", "y|C|d"))   # an uncommitted edit that must not reach the graph
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": base})
    calls = _patch_ingest_and_projection(monkeypatch)

    result = vs.sync(repo)

    assert calls["rebuild_in_batches"] == [sorted(_key(k) for k in _FCA)]
    assert calls["rebuild_groups"] == [[[_key(k) for k in _ACME], [_key(k) for k in _FCA]]]
    assert (result["same_as_groups"], result["same_as_keys"]) == (1, 2)
    assert _bookmarks(repo) == (head, head)


def _write_link_group(path, *group):
    path.write_text("groups:\n  - canonical: \"%s\"\n    mode: link\n    members:\n%s\n" % (
        group[0], "\n".join(f'      - "{m}"' for m in group)), encoding="utf-8")


def test_classify_diff_sees_a_mode_only_flip(repo, monkeypatch):
    path, base = _same_as_base(repo, monkeypatch, _ACME)
    _write_link_group(path, *_ACME)
    _commit_all(repo, "merge -> link")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert plan.same_as_keys == sorted(_key(k) for k in _ACME)
    assert plan.same_as_groups == 2, "the merge version and the link version"


def test_sync_passes_the_heads_link_canonicals_to_the_rebuild(repo, monkeypatch):
    path, base = _same_as_base(repo, monkeypatch, _ACME)
    _write_link_group(path, *_ACME)
    _commit_all(repo, "merge -> link")
    _write_groups(path, _ACME)   # an uncommitted flip back, which must not count
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": base})
    calls = _patch_ingest_and_projection(monkeypatch)

    vs.sync(repo)

    assert calls["rebuild_links"] == [{_key(_ACME[0])}]


def test_sync_rebuilds_a_replayed_documents_whole_group(repo, monkeypatch):
    """A document observing one member of a committed group dirties the whole
    group: `projection.rebuild` folds only the members it is handed."""
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _write_groups(_patch_same_as(monkeypatch, repo), _ACME)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _commit_all(repo, "group and a doc")
    calls = _patch_ingest_and_projection(monkeypatch, deferred_keys_by_doc={"doc1": [list(_key(_ACME[1]))]})

    vs.sync(repo, bootstrap_empty=True)

    assert calls["rebuild_in_batches"] == [sorted(_key(k) for k in _ACME)]


def test_a_domain_scoped_same_as_sync_does_not_advance_the_bookmarks(repo, monkeypatch):
    path, base = _same_as_base(repo, monkeypatch, _ACME)
    _write_groups(path, _ACME, ("x|C|legal", "y|C|legal"))
    _commit_all(repo, "legal group")
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": base})
    calls = _patch_ingest_and_projection(monkeypatch)

    result = vs.sync(repo, domains=["legal"])

    assert calls["rebuild_in_batches"] == [[_key("x|C|legal"), _key("y|C|legal")]]
    assert result["cursor_advanced"] is False
    assert _bookmarks(repo) == (None, None)


def test_a_same_as_dry_run_reports_what_the_real_run_rebuilds_and_writes_nothing(repo, monkeypatch):
    path, base = _same_as_base(repo, monkeypatch, _ACME)
    _write_groups(path, _ACME, _FCA)
    _commit_all(repo, "add fca")
    from artmind.vault import VaultLayout, read_state, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": base})
    calls = _patch_ingest_and_projection(monkeypatch)

    dry = vs.sync(repo, dry_run=True)

    assert (dry["same_as_groups"], dry["same_as_keys"]) == (1, 2)
    assert calls["rebuild_in_batches"] == []
    assert read_state(VaultLayout(repo)) == {"last_synced_commit": base}
    real = vs.sync(repo)
    assert (real["same_as_groups"], real["same_as_keys"]) == (dry["same_as_groups"], dry["same_as_keys"])


# ── track C: curation records (spec 2026-09-26 §7, §14 A6) ──────────────────


class _Rows:
    def __init__(self, rows=()):
        self._rows = list(rows)

    def single(self):
        return self._rows[0] if self._rows else None

    def data(self):
        return list(self._rows)


class _CurationGraph:
    """The graph side of curation records: answers the fingerprint read from
    `fingerprints`, records every statement, and runs write transactions
    against itself. `events` is shared with other fakes to check ordering."""

    def __init__(self, events):
        self.calls = []
        self.fingerprints: dict[str, str | None] = {}
        self.events = events
        #: The entity ids this graph holds (the edges statement matches both or
        #: nothing) and the chunk ids it holds (None: every chunk exists).
        self.entities: set[str] = {"ea", "eb"}
        self.chunks: set[str] | None = None
        #: What every fingerprint statement sent, in order.
        self.fingerprinted: list[dict] = []
        #: The fingerprints the other kinds' records carry in the graph,
        #: `{kind: {record id: fingerprint}}` (`fingerprints` is the conflicts').
        self.kind_fingerprints: dict[str, dict[str, str | None]] = {}
        #: Every fingerprint read the graph answered, `(kind, ids sent)`.
        self.reads: list[tuple[str, list[str]]] = []
        #: The document ids this graph holds, for the statements that match a
        #: supersession's two documents or a retirement's one (None: all exist).
        self.documents: set[str] | None = None

    #: A literal fragment of each kind's fingerprint read (never the module's
    #: own constant, so corrupting a kind's query is seen by the test).
    _READS = (
        ("MATCH (co:Conflict) WHERE co.id IN $ids", "conflicts"),
        ("d.lifecycle_record IN $ids", "lifecycle"),
        ("MATCH ()-[s:SUPERSEDES]->() WHERE s.record_id IN $ids", "supersessions"),
        ("MATCH (s:Synthesis) WHERE s.id IN $ids", "syntheses"),
    )

    def _held(self, kind):
        return self.fingerprints if kind == "conflicts" else self.kind_fingerprints.setdefault(kind, {})

    def _exists(self, *doc_ids):
        return self.documents is None or all(d in self.documents for d in doc_ids)

    def run(self, cypher, **params):
        self.calls.append((cypher, params))
        if "co.record_fingerprint = $fingerprint" in cypher:   # whichever statement carries it
            self.fingerprinted.append(params)
            self.fingerprints[params["id"]] = params["fingerprint"]
        if "MATCH (a:Entity {_id: $idA}" in cypher:
            return _Rows([{"n": 1 if {params["idA"], params["idB"]} <= self.entities else 0}])
        if "MERGE (co)-[:EVIDENCE" in cypher:
            wanted = {e["chunk_id"] for e in params["evidence"]}
            return _Rows([{"n": len(wanted if self.chunks is None else wanted & self.chunks)}])
        if "co.record_fingerprint = $fingerprint" in cypher:
            return _Rows()
        for marker, kind in self._READS:
            if marker in cypher:
                self.reads.append((kind, list(params["ids"])))
                held = self._held(kind)
                return _Rows({"id": i, "fingerprint": held[i]} for i in params["ids"] if i in held)
        if cypher.strip().startswith("MERGE (s:Synthesis {id: $id})"):
            self._held("syntheses")[params["id"]] = params["props"]["record_fingerprint"]
            return _Rows()
        if "MERGE (newer)-[s:SUPERSEDES" in cypher:
            found = self._exists(params["newer"], params["older"])
            if found:
                self._held("supersessions")[params["id"]] = params["fingerprint"]
            return _Rows([{"n": 1 if found else 0}])
        if "SET d.lifecycle_record = $id" in cypher:
            found = self._exists(params["doc_id"])
            if found:
                self._held("lifecycle")[params["id"]] = params["fingerprint"]
            return _Rows([{"n": 1 if found else 0}])
        if cypher.strip().startswith("MERGE (co:Conflict {id: $id})"):
            self.events.append(("apply", params["id"]))
        if "DETACH DELETE co" in cypher:
            self.events.append(("remove", params["id"]))
        return _Rows()

    def execute_write(self, fn, *args, **kwargs):
        return fn(self, *args, **kwargs)

    def applied(self):
        return [p for c, p in self.calls if c.strip().startswith("MERGE (co:Conflict {id: $id})")]


@pytest.fixture()
def curation_graph(monkeypatch):
    from contextlib import contextmanager

    import artmind.graph_query as graph_query

    fake = _CurationGraph(events=[])

    @contextmanager
    def _session(access_mode=None, *, timeout=None):
        yield fake

    monkeypatch.setattr(graph_query, "neo4j_session", _session)
    return fake


def _patch_curation_dir(monkeypatch, vault_dir):
    import paths

    target = vault_dir / ".artmind" / "data" / "curation"
    monkeypatch.setattr(paths, "CURATION_DIR", target)
    return target


def _conflict(record_id, *, status="open", domains=("banking.ops", "banking.risk")):
    return {
        "id": record_id, "verdict": "conflicting_claims", "aspect": "limit", "claim_a": "A", "claim_b": "B",
        "severity": "high", "entity_class": "POLICY",
        "entities": [{"side": "a", "id": "ea", "key": "a|POLICY|x", "name": "A", "domain": domains[0]},
                     {"side": "b", "id": "eb", "key": "b|POLICY|y", "name": "B", "domain": domains[-1]}],
        "domains": list(domains), "evidence": [], "status": status, "resolution_reason": None,
        "resolved_at": None, "detected_at": "t0", "detected_by_model": "m", "source": "adjudicator",
    }


def _curation_base(repo, monkeypatch, *records):
    from artmind import curation_records

    _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _patch_curation_dir(monkeypatch, repo)
    for record in records:
        curation_records.write_record("conflicts", record)
    (repo / "a.txt").write_text("x")
    _commit_all(repo, "base")
    return vs.head_sha(repo)


def test_classify_diff_applies_added_and_changed_records_and_removes_deleted_ones(repo, monkeypatch):
    from artmind import curation_records

    base = _curation_base(repo, monkeypatch, _conflict("c1"), _conflict("c2"))
    curation_records.write_record("conflicts", _conflict("c1", status="resolved"))
    curation_records.delete_record("conflicts", "c2")
    curation_records.write_record("conflicts", _conflict("c3"))
    curation = repo / ".artmind" / "data" / "curation"
    (curation / "conflicts" / "notes.txt").write_text("ignored")
    (curation / "unknown_kind").mkdir()
    (curation / "unknown_kind" / "x.json").write_text("{}")
    _commit_all(repo, "resolve c1, drop c2, add c3")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert sorted(plan.curation) == [
        ("conflicts", "c1", "apply"), ("conflicts", "c2", "remove"), ("conflicts", "c3", "apply"),
    ]


def test_classify_diff_scopes_curation_by_the_records_domains(repo, monkeypatch):
    from artmind import curation_records

    base = _curation_base(repo, monkeypatch, _conflict("gone", domains=("legal",)))
    curation_records.write_record("conflicts", _conflict("bank", domains=("banking.ops", "legal")))
    curation_records.write_record("conflicts", _conflict("law", domains=("legal",)))
    curation_records.delete_record("conflicts", "gone")
    _commit_all(repo, "two added, one removed")

    assert sorted(vs.classify_diff(repo, base, vs.head_sha(repo), domains=["banking"]).curation) == [
        ("conflicts", "bank", "apply"),
    ]
    assert sorted(vs.classify_diff(repo, base, vs.head_sha(repo), domains=["legal"]).curation) == [
        ("conflicts", "bank", "apply"), ("conflicts", "gone", "remove"), ("conflicts", "law", "apply"),
    ]


def test_sync_applies_a_record_as_committed_not_as_in_the_working_tree(repo, monkeypatch, curation_graph):
    from artmind import curation_records

    base = _curation_base(repo, monkeypatch)
    curation_records.write_record("conflicts", _conflict("c1", status="resolved"))
    _commit_all(repo, "c1 resolved")
    committed = (repo / ".artmind" / "data" / "curation" / "conflicts" / "c1.json").read_bytes()
    curation_records.write_record("conflicts", _conflict("c1", status="dismissed"))   # uncommitted
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": base})
    _patch_ingest_and_projection(monkeypatch)

    result = vs.sync(repo)

    applied = curation_graph.applied()
    assert [(p["id"], p["status"]) for p in applied] == [("c1", "resolved")]
    assert curation_graph.fingerprinted == [{"id": "c1", "fingerprint": curation_records.fingerprint(committed)}]
    assert result["curation"] == {"conflicts": {"apply": 1, "remove": 0}}
    assert _bookmarks(repo) == (vs.head_sha(repo), vs.head_sha(repo))


def test_sync_removes_a_deleted_record(repo, monkeypatch, curation_graph):
    from artmind import curation_records

    base = _curation_base(repo, monkeypatch, _conflict("c1"))
    curation_records.delete_record("conflicts", "c1")
    _commit_all(repo, "drop c1")
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": base})
    _patch_ingest_and_projection(monkeypatch)

    vs.sync(repo)

    assert curation_graph.events == [("remove", "c1")]
    assert ("MATCH (:Entity)-[r:CONFLICTS_WITH {conflict_id: $id}]->(:Entity) DELETE r", {"id": "c1"}) in curation_graph.calls


def test_an_incompletely_applied_record_is_not_skipped_by_the_next_sync(repo, monkeypatch, curation_graph):
    """The record's entity `eb` has not been replayed here yet, so apply leaves
    the node edge-less. If it also stamped the fingerprint, the next sync's
    `drop_unchanged_curation` would see a match and skip the record forever."""
    from artmind import curation_records

    base = _curation_base(repo, monkeypatch)
    curation_records.write_record("conflicts", _conflict("c1"))
    _commit_all(repo, "a conflict between ea and eb")
    head = vs.head_sha(repo)
    curation_graph.entities = {"ea"}   # eb is absent

    plan = vs.classify_diff(repo, base, head)
    vs._apply_curation(repo, base, head, plan.curation, "post")

    assert curation_graph.fingerprinted == [], "an incomplete apply must not stamp the fingerprint"
    assert [p["id"] for p in curation_graph.applied()] == ["c1"], "the node was still written"
    again = vs.classify_diff(repo, base, head)
    assert vs.drop_unchanged_curation(repo, again) == 0
    assert again.curation == [("conflicts", "c1", "apply")], "the next sync applies it again"

    curation_graph.entities = {"ea", "eb"}   # eb arrives
    vs._apply_curation(repo, base, head, again.curation, "post")

    assert [p["id"] for p in curation_graph.fingerprinted] == ["c1"]
    healed = vs.classify_diff(repo, base, head)
    assert vs.drop_unchanged_curation(repo, healed) == 1
    assert healed.curation == []


def test_a_record_with_a_missing_evidence_chunk_is_not_skipped_by_the_next_sync(repo, monkeypatch, curation_graph):
    from artmind import curation_records

    base = _curation_base(repo, monkeypatch)
    record = _conflict("c1")
    record["evidence"] = [{"side": "a", "chunk_id": "d1_001", "doc_id": "d1"},
                          {"side": "b", "chunk_id": "d2_004", "doc_id": "d2"}]
    curation_records.write_record("conflicts", record)
    _commit_all(repo, "a conflict with evidence")
    head = vs.head_sha(repo)
    curation_graph.chunks = {"d1_001"}   # d2_004's document is not replayed yet

    plan = vs.classify_diff(repo, base, head)
    vs._apply_curation(repo, base, head, plan.curation, "post")

    assert curation_graph.fingerprinted == []
    again = vs.classify_diff(repo, base, head)
    assert vs.drop_unchanged_curation(repo, again) == 0


def test_removing_a_record_whose_base_version_is_unreadable_warns_and_still_removes(repo, monkeypatch, curation_graph):
    from loguru import logger

    _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    folder = _patch_curation_dir(monkeypatch, repo) / "conflicts"
    folder.mkdir(parents=True)
    (folder / "c9.json").write_text("this is not json")
    _commit_all(repo, "a corrupt record")
    base = vs.head_sha(repo)
    (folder / "c9.json").unlink()
    _commit_all(repo, "drop it")

    messages: list[str] = []
    sink_id = logger.add(lambda message: messages.append(message.record["message"]), level="WARNING")
    try:
        vs._apply_curation(repo, base, vs.head_sha(repo), [("conflicts", "c9", "remove")], "post")
    finally:
        logger.remove(sink_id)

    assert any("conflicts" in m and "c9" in m and base[:12] in m for m in messages), messages
    assert ("MATCH (co:Conflict {id: $id, _source: 'adjudicator'}) DETACH DELETE co", {"id": "c9"}) in curation_graph.calls


def test_sync_skips_a_record_the_shared_graph_already_carries(repo, monkeypatch, curation_graph):
    from artmind import curation_records

    base = _curation_base(repo, monkeypatch)
    fp = curation_records.write_record("conflicts", _conflict("c1"))
    curation_records.write_record("conflicts", _conflict("c2"))
    _commit_all(repo, "two conflicts detected on the other machine")
    curation_graph.fingerprints = {"c1": fp, "c2": "an older version"}
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": base})
    _patch_ingest_and_projection(monkeypatch)

    result = vs.sync(repo)

    assert [p["id"] for p in curation_graph.applied()] == ["c2"]
    assert result["curation_unchanged"] == 1
    reads = [p for c, p in curation_graph.calls if "record_fingerprint AS fingerprint" in c]
    assert reads == [{"ids": ["c1", "c2"]}], "one fingerprint read for the kind"


@pytest.mark.parametrize("kind,make", [
    ("lifecycle", lambda: _lifecycle("docid-1")),
    ("supersessions", lambda: _supersession_record("d2", "d1")),
    ("syntheses", lambda: _synthesis("widget")),
])
def test_a_pre_phase_record_is_never_skipped_by_its_fingerprint(repo, monkeypatch, curation_graph, kind, make):
    """A pre-phase record stamps its fingerprint in its own transaction, but
    the keys it returns only reach the union rebuild in memory. If that
    rebuild (or a later pre record) fails, the graph carries the fingerprint
    while the keys were never rebuilt -- skipping the record on the retry
    would strand them for good. So it is ALWAYS re-applied (idempotent), and
    the graph is not even asked about it."""
    from artmind import curation_records

    base = _empty_curation_base(repo, monkeypatch)
    record = make()
    fp = curation_records.write_record(kind, record)
    _commit_all(repo, f"a {kind} record")
    curation_graph._held(kind)[record["id"]] = fp   # the graph carries exactly this version already
    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert vs.drop_unchanged_curation(repo, plan) == 0
    assert plan.curation == [(kind, record["id"], "apply")]
    assert curation_graph.reads == [], "no fingerprint read for a pre-phase kind"


def test_a_failed_union_rebuild_does_not_strand_a_synthesis_key_on_the_retry(repo, monkeypatch, curation_graph):
    """The synthesis apply commits (and stamps its fingerprint) before the
    union rebuild; the rebuild then fails, so the bookmark stays. On the
    retry the record must be applied again so its key rejoins the rebuild --
    otherwise the entity's description would stay stale while `vault status`
    says current."""
    import artmind.table2graph as t2g
    from artmind.vault import VaultLayout, write_state

    base = _empty_curation_base(repo, monkeypatch)
    record = _synthesis("widget")
    from artmind import curation_records
    fp = curation_records.write_record("syntheses", record)
    _commit_all(repo, "a synthesis")
    head = vs.head_sha(repo)
    write_state(VaultLayout(repo), {"last_synced_commit": base})
    _patch_ingest_and_projection(monkeypatch)

    def _boom(keys, groups=None, link_canonicals=None):
        raise RuntimeError("union rebuild failed")

    monkeypatch.setattr(t2g, "_rebuild_in_batches", _boom)
    with pytest.raises(RuntimeError, match="union rebuild failed"):
        vs.sync(repo)

    assert curation_graph._held("syntheses") == {record["id"]: fp}, "the apply committed and stamped"
    assert _bookmarks(repo) == (None, None), "the bookmark did not move"

    calls = _patch_ingest_and_projection(monkeypatch)
    result = vs.sync(repo)

    assert calls["rebuild_in_batches"] == [[("widget", "RATE", "banking")]], "the key rejoined the rebuild"
    assert (result["curation"], result["curation_unchanged"]) == ({"syntheses": {"apply": 1, "remove": 0}}, 0)
    assert _bookmarks(repo) == (head, head)


def test_conflicts_are_applied_after_the_projection_rebuild(repo, monkeypatch, curation_graph):
    """CONFLICTS_WITH joins two :Entity nodes the rebuild creates on a local
    graph; applied first, it would MATCH nothing."""
    from artmind import curation_records
    import artmind.table2graph as t2g

    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _patch_curation_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    curation_records.write_record("conflicts", _conflict("c1"))
    _commit_all(repo, "a doc and a conflict")
    _patch_ingest_and_projection(monkeypatch, deferred_keys_by_doc={"doc1": [["a", "POLICY", "x"]]})
    monkeypatch.setattr(
        t2g, "_rebuild_in_batches",
        lambda keys, groups=None, link_canonicals=None: curation_graph.events.append(("rebuild", len(keys))) or {"keys": len(keys)},
    )

    vs.sync(repo, bootstrap_empty=True)

    assert curation_graph.events == [("rebuild", 1), ("apply", "c1")]


def test_a_curation_dry_run_reports_what_the_real_run_applies_and_writes_nothing(repo, monkeypatch, curation_graph):
    from artmind import curation_records

    base = _curation_base(repo, monkeypatch, _conflict("c1"))
    curation_records.write_record("conflicts", _conflict("c2"))
    curation_records.delete_record("conflicts", "c1")
    _commit_all(repo, "c2 in, c1 out")
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": base})
    _patch_ingest_and_projection(monkeypatch)

    dry = vs.sync(repo, dry_run=True)

    assert dry["curation"] == {"conflicts": {"apply": 1, "remove": 1}}
    assert curation_graph.events == []
    real = vs.sync(repo)
    assert real["curation"] == dry["curation"]
    assert sorted(curation_graph.events) == [("apply", "c2"), ("remove", "c1")]


def test_a_record_whose_id_disagrees_with_its_file_name_fails_the_sync(repo, monkeypatch, curation_graph):
    base = _curation_base(repo, monkeypatch)
    folder = repo / ".artmind" / "data" / "curation" / "conflicts"
    folder.mkdir(parents=True, exist_ok=True)
    import json
    (folder / "c1.json").write_text(json.dumps(_conflict("someone-else")))
    _commit_all(repo, "a hand-edited record")
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": base})
    _patch_ingest_and_projection(monkeypatch)

    with pytest.raises(vs.VaultSyncError, match="not a conflicts record for id 'c1'"):
        vs.sync(repo)
    assert _bookmarks(repo) == (None, None)


# ── `artmind update` folders replay like documents (spec 2026-09-26 §7) ──────


def _write_update_folder(kg_dir, domain, session_id, draft_id, raw_text="Alice is the CEO."):
    from artmind.ingest import write_staging

    chat_id = f"update:{session_id}:{draft_id}"
    folder = kg_dir / domain / f"update__{session_id}__{draft_id}"
    write_staging(folder, {
        "document.json": {"id": chat_id, "source_kind": "user_chat", "_domain": domain,
                          "raw_text": raw_text, "session_id": session_id},
        "chunks.json": [],
        "observations.json": [{"id": "o1", "key": "alice|PERSON|general", "doc_id": chat_id, "chunk_id": chat_id}],
        "relationships.json": [],
    })
    return folder, chat_id


def test_sync_replays_an_update_folder_as_a_user_chat_and_embeds_it(repo, monkeypatch, curation_graph):
    import artmind.ingest as ing
    import artmind.update as upd

    real_write = ing._write_to_neo4j
    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    folder, chat_id = _write_update_folder(kg_dir, "general", "s1", 7)
    _commit_all(repo, "an update confirmed on the other machine")
    _write_update_folder(kg_dir, "general", "s1", 7, raw_text="an uncommitted edit")
    _patch_ingest_and_projection(monkeypatch)
    monkeypatch.setattr(ing, "_write_to_neo4j", real_write)
    monkeypatch.setattr(ing, "_ensure_neo4j_schema", lambda *a, **k: None)
    embedded = []
    monkeypatch.setattr(upd, "embed_user_chats", lambda **kw: embedded.append(kw) or 0)

    vs.sync(repo, bootstrap_empty=True)

    chats = [p for c, p in curation_graph.calls if "CREATE (n:UserChat {id: $id})" in c]
    assert [(p["id"], p["props"]["raw_text"]) for p in chats] == [(chat_id, "Alice is the CEO.")]
    assert not [c for c, _ in curation_graph.calls if "CREATE (n:Document {id: $id})" in c], "a chat is never a :Document"
    assert embedded == [{"domain": "general"}]


def test_a_shared_graph_that_already_has_the_update_does_not_replay_it(repo, monkeypatch, graph):
    import artmind.update as upd
    from artmind import sync_state

    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    folder, chat_id = _write_update_folder(kg_dir, "general", "s1", 7)
    _commit_all(repo, "an update the other machine already wrote to the shared graph")
    graph.fingerprints[chat_id] = sync_state.folder_fingerprint(folder)
    calls = _patch_ingest_and_projection(monkeypatch)
    embedded = []
    monkeypatch.setattr(upd, "embed_user_chats", lambda **kw: embedded.append(kw) or 0)

    result = vs.sync(repo, bootstrap_empty=True)

    assert calls["write_to_neo4j"] == []
    assert result["unchanged"] == 1
    assert graph.fingerprint_reads == [[chat_id]], "the graph was asked about the chat's own id, once"
    assert embedded == []


def test_a_deleted_update_folder_retracts_its_user_chat(repo, monkeypatch):
    import shutil

    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    folder, chat_id = _write_update_folder(kg_dir, "general", "s1", 7)
    _commit_all(repo, "an update")
    base = vs.head_sha(repo)
    shutil.rmtree(folder)
    _commit_all(repo, "the update retracted")
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": base})
    calls = _patch_ingest_and_projection(monkeypatch)

    vs.sync(repo)

    assert calls["retract_document"] == [(chat_id, "general")]


# ── pending work counts updates, curation records and same-as groups (§6 A4) ──


def test_pending_work_counts_an_update_folder_the_graph_lacks_as_a_doc(repo, monkeypatch, graph):
    from artmind import sync_state

    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    (repo / "a.txt").write_text("x")
    _commit_all(repo, "base")
    base = vs.head_sha(repo)
    folder, chat_id = _write_update_folder(kg_dir, "general", "s1", 7)
    _commit_all(repo, "an update")
    head = vs.head_sha(repo)

    pending = vs.pending_work(repo, head, vs.Bookmarks(graph=base, structured=head))
    assert (pending["graph"]["state"], pending["graph"]["docs"]) == ("behind", 1)
    assert graph.fingerprint_reads == [[chat_id]], "the update is counted by its chat id, not its folder name"

    graph.fingerprints[chat_id] = sync_state.folder_fingerprint(folder)
    pending = vs.pending_work(repo, head, vs.Bookmarks(graph=base, structured=head))
    assert (pending["graph"]["state"], pending["graph"]["docs"]) == ("current", 0)


def test_pending_work_counts_only_curation_records_the_graph_does_not_hold(repo, monkeypatch, curation_graph):
    from artmind import curation_records

    base = _curation_base(repo, monkeypatch, _conflict("gone"), _conflict("kept-gone"), _conflict("stale"))
    fp = curation_records.write_record("conflicts", _conflict("applied"))
    curation_records.write_record("conflicts", _conflict("new"))
    curation_records.delete_record("conflicts", "gone")
    curation_records.delete_record("conflicts", "kept-gone")
    curation_records.write_record("conflicts", _conflict("stale", status="resolved"))
    _commit_all(repo, "two added, two removed, one changed")
    head = vs.head_sha(repo)
    # "applied" is already in the graph at this version; "gone" is still in
    # the graph; "kept-gone" was already removed from it; "stale" is in the
    # graph too, but under the fingerprint from before it changed -- present
    # AND different from what's committed at head, which must count as
    # pending exactly like an absent record does (not just "held is None").
    curation_graph.fingerprints = {"applied": fp, "gone": "whatever", "stale": "an outdated fingerprint"}

    pending = vs.pending_work(repo, head, vs.Bookmarks(graph=base, structured=head))

    assert (pending["graph"]["state"], pending["graph"]["curation"], pending["graph"]["docs"]) == ("behind", 3, 0)


def test_pending_work_counts_changed_same_as_groups(repo, monkeypatch, graph):
    path, base = _same_as_base(repo, monkeypatch, _ACME)
    _write_groups(path, _ACME, _FCA)
    _commit_all(repo, "add fca")
    head = vs.head_sha(repo)

    pending = vs.pending_work(repo, head, vs.Bookmarks(graph=base, structured=head))

    assert (pending["graph"]["state"], pending["graph"]["same_as_groups"]) == ("behind", 1)


def test_the_staleness_line_names_curation_and_same_as_only_when_pending():
    report = {"bookmark": "b", "state": "behind", "docs": 1, "tables": [], "curation": 2, "same_as_groups": 1, "detail": None}

    assert vs.staleness_message({"graph": report, "structured": _current("b")}) == (
        "artmind: graph is 1 docs / 0 tables / 2 curation records / 1 same-as groups behind the vault"
        " — run `artmind vault sync`"
    )
    only_curation = dict(report, docs=0, same_as_groups=0)
    assert vs.staleness_message({"graph": only_curation, "structured": _current("b")}) == (
        "artmind: graph is 0 docs / 0 tables / 2 curation records behind the vault — run `artmind vault sync`"
    )
    assert vs.staleness_message({"graph": _current("b"), "structured": _current("b")}) is None


def test_vault_status_prints_pending_curation_on_the_graph_line(capsys):
    from artmind.cli import _echo_sync_status

    _echo_sync_status({
        "head": "h", "graph_error": None, "legacy_cursor": None, "operation_in_progress": None,
        "unresolved_conflicts": [], "message": None,
        "stores": {
            "graph": {"bookmark": "b", "state": "behind", "docs": 0, "tables": [], "curation": 3,
                      "same_as_groups": 0, "detail": None},
            "structured": {"bookmark": "b", "state": "current", "docs": 0, "tables": [], "detail": None},
        },
    })

    assert "graph      b  0 docs / 0 tables / 3 curation records behind" in capsys.readouterr().out


def test_sync_applies_and_removes_supersession_records(repo, monkeypatch, curation_graph):
    from artmind import curation_records, supersession_records

    def _supersession(newer, older):
        return {"id": supersession_records.record_id(newer, older, "document"), "newer_doc_id": newer,
                "older_doc_id": older, "scope": "document", "effective": "2026-03-01",
                "detected_by": "manual", "domains": ["banking"]}

    _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _patch_curation_dir(monkeypatch, repo)
    gone = _supersession("d2", "d1")
    curation_records.write_record("supersessions", gone)
    (repo / "a.txt").write_text("x")
    _commit_all(repo, "base")
    base = vs.head_sha(repo)
    added = _supersession("d3", "d2")
    curation_records.write_record("supersessions", added)
    curation_records.delete_record("supersessions", gone["id"])
    _commit_all(repo, "d3 supersedes d2; d2 no longer supersedes d1")
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": base})
    _patch_ingest_and_projection(monkeypatch)

    result = vs.sync(repo)

    merges = [p for c, p in curation_graph.calls if "MERGE (newer)-[s:SUPERSEDES" in c]
    deletes = [p for c, p in curation_graph.calls if "MATCH (newer)-[s:SUPERSEDES {scope: $scope}]->(older)" in c]
    assert [(p["newer"], p["older"]) for p in merges] == [("d3", "d2")]
    assert deletes == [{"newer": "d2", "older": "d1", "scope": "document"}], "removed from the record as it was at base"
    recomputes = [p for c, p in curation_graph.calls if "older.superseded_by = CASE" in c]
    assert recomputes == [{"older": "d2"}, {"older": "d1"}], "each apply and removal re-derives its older document"
    assert result["curation"] == {"supersessions": {"apply": 1, "remove": 1}}


# ── lifecycle records: a retirement travels, and survives a replay ───────────


def _lifecycle(doc_id, domain="banking"):
    from artmind import lifecycle_records

    return {"id": lifecycle_records.record_id(doc_id), "doc_id": doc_id, "domain": domain, "status": "retired"}


def test_sync_re_applies_a_committed_retirement_after_replaying_the_document(repo, monkeypatch, curation_graph):
    """The document's folder changed but its (older) lifecycle record did
    not: the replay revives the node, so the record must be applied again."""
    from artmind import curation_records

    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _patch_curation_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    curation_records.write_record("lifecycle", _lifecycle("docid-1"))
    _commit_all(repo, "doc1, retired")
    base = vs.head_sha(repo)
    (kg_dir / "banking" / "doc1" / "observations.json").write_text('[{"id": "o2"}]')
    _commit_all(repo, "doc1 re-extracted")
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": base})
    calls = _patch_ingest_and_projection(monkeypatch)

    dry = vs.sync(repo, dry_run=True)
    result = vs.sync(repo)

    assert [Path(p).name for p, _ in calls["write_to_neo4j"]] == ["doc1"]
    marks = [p for c, p in curation_graph.calls if "SET d.lifecycle_record = $id" in c]
    assert [p["doc_id"] for p in marks] == ["docid-1"]
    assert dry["curation"] == result["curation"] == {"lifecycle": {"apply": 1, "remove": 0}}


def test_pending_work_counts_the_retirement_a_replay_re_applies(repo, monkeypatch, curation_graph, graph):
    """`vault status` must agree with what the sync will do: a document the
    graph lacks is replayed, and its (unchanged) lifecycle record is applied
    again after it. A document the graph already carries is not replayed, so
    its record is not re-applied either."""
    from artmind import curation_records, sync_state

    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _patch_curation_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    curation_records.write_record("lifecycle", _lifecycle("docid-1"))
    _commit_all(repo, "doc1, retired")
    base = vs.head_sha(repo)
    (kg_dir / "banking" / "doc1" / "observations.json").write_text('[{"id": "o2"}]')
    _commit_all(repo, "doc1 re-extracted")
    head = vs.head_sha(repo)
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": base})
    _patch_ingest_and_projection(monkeypatch)

    pending = vs.pending_work(repo, head, vs.Bookmarks(graph=base, structured=head))
    dry = vs.sync(repo, dry_run=True)

    assert (pending["graph"]["docs"], pending["graph"]["curation"]) == (1, 1), "the replay and its re-applied retirement"
    assert dry["curation"] == {"lifecycle": {"apply": 1, "remove": 0}}

    graph.fingerprints["docid-1"] = sync_state.folder_fingerprint(kg_dir / "banking" / "doc1")
    pending = vs.pending_work(repo, head, vs.Bookmarks(graph=base, structured=head))

    assert (pending["graph"]["state"], pending["graph"]["docs"], pending["graph"]["curation"]) == ("current", 0, 0)
    assert vs.sync(repo, dry_run=True)["curation"] == {}


def _capture_warnings():
    from loguru import logger

    messages: list[str] = []
    sink_id = logger.add(lambda message: messages.append(message.record["message"]), level="WARNING")
    return messages, lambda: logger.remove(sink_id)


@pytest.mark.parametrize("kind,make,missing", [
    ("supersessions", lambda: _supersession_record("d2", "d1"), ("d2", "d1")),
    ("lifecycle", lambda: _lifecycle("docid-1"), ("docid-1",)),
])
def test_applying_a_record_whose_documents_are_absent_warns_and_stamps_nothing(
    repo, monkeypatch, curation_graph, kind, make, missing
):
    """The statement matches nothing when a target document is not in this
    graph (yet): no edge, no mark -- a silent no-op the bookmark then moves
    past. It stays a no-op (the next sync that has the documents applies it
    again), but says so."""
    from artmind import curation_records

    base = _empty_curation_base(repo, monkeypatch)
    record = make()
    curation_records.write_record(kind, record)
    _commit_all(repo, f"a {kind} record")
    head = vs.head_sha(repo)
    plan = vs.classify_diff(repo, base, head)
    curation_graph.documents = set()

    messages, stop = _capture_warnings()
    try:
        vs._apply_curation(repo, base, head, plan.curation, "pre")
    finally:
        stop()

    assert any(kind in m and record["id"] in m and all(d in m for d in missing) for m in messages), messages
    assert curation_graph._held(kind) == {}, "no fingerprint was written"

    curation_graph.documents = {"d1", "d2", "docid-1"}
    messages, stop = _capture_warnings()
    try:
        vs._apply_curation(repo, base, head, plan.curation, "pre")
    finally:
        stop()

    assert messages == [], "a record that matched warns of nothing"
    assert list(curation_graph._held(kind)) == [record["id"]]


def test_sync_restores_a_document_whose_lifecycle_record_was_deleted(repo, monkeypatch, curation_graph):
    from artmind import curation_records

    _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _patch_curation_dir(monkeypatch, repo)
    curation_records.write_record("lifecycle", _lifecycle("docid-1"))
    (repo / "a.txt").write_text("x")
    _commit_all(repo, "retired")
    base = vs.head_sha(repo)
    curation_records.delete_record("lifecycle", _lifecycle("docid-1")["id"])
    _commit_all(repo, "docs restore")
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": base})
    _patch_ingest_and_projection(monkeypatch)

    vs.sync(repo)

    guards = [p for c, p in curation_graph.calls if "RETURN count(d) AS n" in c and "lifecycle_record" in c]
    assert guards == [{"doc_id": "docid-1", "id": _lifecycle("docid-1")["id"]}], "the doc id comes from the record at base"


def test_sync_applies_a_synthesis_before_the_rebuild_and_rebuilds_its_key(repo, monkeypatch, curation_graph):
    """The rebuild reads `:Synthesis` back through its synthesis_loader, so
    the node must exist first -- and its key must be in the rebuild."""
    from artmind import curation_records, synthesis_records
    from artmind.observations import entity_id
    import artmind.table2graph as t2g

    key = ("widget rate", "RATE_ENTRY", "banking")
    _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _patch_curation_dir(monkeypatch, repo)
    curation_records.write_record("syntheses", synthesis_records.record_from(key, {
        "id": entity_id(key), "text": "Synthesised.", "observation_set_hash": "h",
        "observation_ids": ["o1"], "created_at": "t", "model": "m",
    }))
    _commit_all(repo, "a synthesis from the other machine")
    _patch_ingest_and_projection(monkeypatch)
    order = []
    real_run = curation_graph.run

    def _run(cypher, **params):
        if cypher.startswith("MERGE (s:Synthesis"):
            order.append("synthesis")
        return real_run(cypher, **params)

    curation_graph.run = _run
    monkeypatch.setattr(t2g, "_rebuild_in_batches", lambda keys, groups=None, link_canonicals=None: order.append(("rebuild", sorted(keys))) or {})

    vs.sync(repo, bootstrap_empty=True)

    assert order == ["synthesis", ("rebuild", [key])]


# ── a curation-only .meta.json change restores registry rows alone ──────────


def _meta(grain="instance", mappings=(), rows=3, columns=("id",), source=None, domain="banking", table="accounts"):
    import json

    meta = {
        "table": {"domain": domain, "table_name": table, "grain": grain, "grain_confirmed": 1,
                  "mapping_status": "ok", "row_count": rows},
        "columns": [{"name": c, "dtype": "BIGINT"} for c in columns],
        "column_mappings": [{"column": c, "entity_class": e, "confirmed": 1} for c, e in mappings],
        "column_roles": [],
    }
    if source is not None:
        meta["table"]["source_path"] = source
    return json.dumps(meta, sort_keys=True)


def _table_base(repo, monkeypatch, tables=(("banking", "accounts"),)):
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    _patch_kg_dir(monkeypatch, repo)
    for domain, table in tables:
        (st_dir / domain).mkdir(parents=True, exist_ok=True)
        (st_dir / domain / f"{table}.csv").write_text("id\n1\n")
        (st_dir / domain / f"{table}.meta.json").write_text(_meta(domain=domain, table=table))
    _commit_all(repo, "a table")
    return st_dir, vs.head_sha(repo)


def test_classify_diff_marks_a_curation_only_meta_change_as_curation(repo, monkeypatch):
    st_dir, base = _table_base(repo, monkeypatch)
    (st_dir / "banking" / "accounts.meta.json").write_text(_meta(grain="lookup", mappings=[("id", "ACCOUNT")]))
    _commit_all(repo, "db grain / db mappings")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert (plan.regenerate_tables, plan.curate_tables) == ([], [("banking", "accounts")])


def test_a_meta_change_beyond_curation_still_regenerates(repo, monkeypatch):
    st_dir, base = _table_base(repo, monkeypatch)
    (st_dir / "banking" / "accounts.meta.json").write_text(_meta(grain="lookup", rows=4))
    _commit_all(repo, "a refresh changed the row count")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert (plan.regenerate_tables, plan.curate_tables) == ([("banking", "accounts")], [])


@pytest.mark.parametrize("change", [
    {"columns": ("id", "extra")},        # schema
    {"source": "elsewhere.csv"},         # source
])
def test_a_meta_schema_or_source_change_alongside_curation_still_regenerates(repo, monkeypatch, change):
    st_dir, base = _table_base(repo, monkeypatch)
    (st_dir / "banking" / "accounts.meta.json").write_text(
        _meta(grain="lookup", mappings=[("id", "ACCOUNT")], **change)
    )
    _commit_all(repo, "curation plus something else")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert (plan.regenerate_tables, plan.curate_tables) == ([("banking", "accounts")], [])


def test_changed_rows_with_curation_still_regenerate(repo, monkeypatch):
    st_dir, base = _table_base(repo, monkeypatch)
    (st_dir / "banking" / "accounts.csv").write_text("id\n1\n2\n")
    (st_dir / "banking" / "accounts.meta.json").write_text(_meta(grain="lookup"))
    _commit_all(repo, "rows and grain")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert (plan.regenerate_tables, plan.curate_tables) == ([("banking", "accounts")], [])


def test_a_table_new_since_base_or_a_bootstrap_regenerates_in_full(repo, monkeypatch):
    st_dir, base = _table_base(repo, monkeypatch)
    (st_dir / "banking" / "loans.csv").write_text("id\n1\n")
    (st_dir / "banking" / "loans.meta.json").write_text(_meta(table="loans"))
    _commit_all(repo, "a new table")
    head = vs.head_sha(repo)

    since = vs.classify_diff(repo, base, head)
    bootstrap = vs.classify_diff(repo, vs.EMPTY_TREE_SHA, head)

    assert (since.regenerate_tables, since.curate_tables) == ([("banking", "loans")], [])
    assert (sorted(bootstrap.regenerate_tables), bootstrap.curate_tables) == (
        [("banking", "accounts"), ("banking", "loans")], [],
    )


def test_a_table_curated_next_to_one_refreshed_is_split_per_table(repo, monkeypatch):
    st_dir, base = _table_base(repo, monkeypatch, tables=(("banking", "accounts"), ("banking", "loans")))
    (st_dir / "banking" / "accounts.meta.json").write_text(_meta(grain="lookup"))
    (st_dir / "banking" / "loans.csv").write_text("id\n1\n2\n")
    (st_dir / "banking" / "loans.meta.json").write_text(_meta(table="loans", rows=4))
    _commit_all(repo, "curate accounts, refresh loans")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert (plan.regenerate_tables, plan.curate_tables) == ([("banking", "loans")], [("banking", "accounts")])


def test_a_source_change_on_a_table_that_is_also_curated_regenerates_it(repo, monkeypatch):
    """A mapping change makes the table's projection stale, so it needs the
    full regenerate -- the curation-only shortcut must not keep it."""
    st_dir, base = _table_base(repo, monkeypatch)
    maps, _ = _patch_table_sources(monkeypatch, repo)
    maps.mkdir(parents=True)
    (maps / "accounts.yaml").write_text(_mapping_yaml("acc*"))
    _commit_all(repo, "a mapping")
    base = vs.head_sha(repo)
    (st_dir / "banking" / "accounts.meta.json").write_text(_meta(grain="lookup"))
    (maps / "accounts.yaml").write_text(_mapping_yaml("accounts"))
    _commit_all(repo, "curate the table and edit its mapping")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert (plan.regenerate_tables, plan.curate_tables) == ([("banking", "accounts")], [])


@pytest.mark.parametrize("before,after", [("{not json", "[also not json"), ("{}garbage", "\xff\xfe")])
def test_two_unparseable_metas_are_not_classified_as_curation_only(repo, monkeypatch, before, after):
    """Both parse to None; None == None must not read as "only curation changed"."""
    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    _patch_kg_dir(monkeypatch, repo)
    (st_dir / "banking").mkdir(parents=True)
    (st_dir / "banking" / "accounts.csv").write_text("id\n1\n")
    meta_file = st_dir / "banking" / "accounts.meta.json"
    meta_file.write_bytes(before.encode("latin-1"))
    _commit_all(repo, "a table with a broken meta")
    base = vs.head_sha(repo)
    meta_file.write_bytes(after.encode("latin-1"))
    _commit_all(repo, "a different broken meta")

    plan = vs.classify_diff(repo, base, vs.head_sha(repo))

    assert (plan.regenerate_tables, plan.curate_tables) == ([("banking", "accounts")], [])


def _patch_curation_track_b(monkeypatch, *, parquet_exists=True):
    calls = _patch_track_b(monkeypatch)
    calls["registry_only"] = []
    calls["staged"] = []   # what sat in the import's src_dir AT CALL TIME: (registry_only, domain, table, meta bytes, csv?)

    def _import(*a, **k):
        # The real import reads `<src_dir>/<domain>/<table>.meta.json`
        # (and a CSV only for a table it loads in full): a src_dir that lacks
        # the meta would make a registry-only restore silently do nothing.
        src_dir = Path(a[0])
        registry_only = bool(k.get("registry_only"))
        for domain, table in k.get("tables"):
            meta_file = src_dir / domain / f"{table}.meta.json"
            assert meta_file.is_file(), f"{meta_file} was not materialised for the import to read"
            calls["staged"].append((
                registry_only, domain, table, meta_file.read_bytes(), (src_dir / domain / f"{table}.csv").is_file(),
            ))
        (calls["registry_only"] if registry_only else calls["import"]).append(list(k.get("tables")))
        return {"tables_loaded": 1}

    monkeypatch.setattr("artmind.structured.text_export.import_structured_text", _import)
    monkeypatch.setattr(
        "artmind.structured.duckdb_adapter.parquet_path_for",
        lambda domain, table: type("P", (), {"is_file": lambda self: parquet_exists})(),
    )
    _patch_ingest_and_projection(monkeypatch)
    return calls


def test_sync_restores_only_registry_rows_for_a_curation_only_change(repo, monkeypatch):
    st_dir, base = _table_base(repo, monkeypatch)
    (st_dir / "banking" / "accounts.meta.json").write_text(_meta(grain="lookup"))
    _commit_all(repo, "db grain --set lookup")
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": base})
    calls = _patch_curation_track_b(monkeypatch)

    dry = vs.sync(repo, dry_run=True)
    assert calls["registry_only"] == [] and calls["catalogue"] == [], "a dry run applies nothing"
    result = vs.sync(repo)

    assert calls["registry_only"] == [[("banking", "accounts")]]
    assert calls["import"] == [] and calls["table_to_graph"] == [], "no parquet rewrite, no re-projection"
    assert (dry["curated_tables"], dry["regenerate_tables"]) == (result["curated_tables"], result["regenerated_tables"]) == (1, 0)
    assert calls["catalogue"] == ["banking"], "the graph's catalogue follows the registry"
    head_meta = subprocess.run(
        ["git", "show", "HEAD:.artmind/data/structured_text/banking/accounts.meta.json"],
        cwd=repo, check=True, capture_output=True,
    ).stdout
    # The committed `.meta.json` was materialised for the import; the CSV was not (rows are untouched).
    assert calls["staged"] == [(True, "banking", "accounts", head_meta, False)]


def test_a_curation_only_change_restores_registry_rows_through_the_real_import(repo, monkeypatch):
    """No mock on `import_structured_text`: the meta materialised from `head`
    is what the registry-only import really reads, and the parquet stays."""
    pytest.importorskip("duckdb")
    import csv as _csv

    import artmind.db as db
    import paths
    from artmind.structured import registry, text_export
    from artmind.structured.duckdb_adapter import parquet_path_for
    from artmind.structured.pipeline import ingest_structured_file
    from artmind.vault import VaultLayout, write_state

    st_dir = _patch_structured_text_dir(monkeypatch, repo)
    _patch_kg_dir(monkeypatch, repo)
    monkeypatch.setattr(db, "DB_PATH", repo.parent / f"{repo.name}-reg.db")
    monkeypatch.setattr(paths, "STRUCTURED_DIR", repo.parent / f"{repo.name}-structured")
    db._init_db()
    (repo.parent / f"{repo.name}-src").mkdir()
    source = repo.parent / f"{repo.name}-src" / "products.csv"
    with open(source, "w", newline="") as f:
        _csv.writer(f).writerows([["id", "name"], [1, "Widget"]])
    ingest_structured_file(source, "banking")
    table = registry.get_table("products", domain="banking")
    text_export.export_structured_text(tables=[table])
    _commit_all(repo, "a table")
    base = vs.head_sha(repo)
    registry.upsert_mapping(table["id"], "name", "PRODUCT", 1.0, confirmed=True)
    text_export.export_structured_text(tables=[registry.get_table("products", domain="banking")], meta_only=True)
    _commit_all(repo, "db mappings")
    assert (st_dir / "banking" / "products.csv").read_bytes()  # rows are committed, unchanged since base
    registry.clear_mappings(table["id"], None)   # this machine's registry, as before the sync
    parquet = parquet_path_for("banking", "products")
    before = parquet.stat().st_mtime_ns
    write_state(VaultLayout(repo), {"last_synced_commit": base})
    _patch_ingest_and_projection(monkeypatch)
    monkeypatch.setattr("artmind.structured.catalogue.project_catalogue", lambda domain: {})

    result = vs.sync(repo)

    assert (result["curated_tables"], result["regenerated_tables"]) == (1, 0)
    restored = registry.get_table("products", domain="banking")
    assert [(m["column"], m["confirmed"]) for m in registry.list_mappings(restored["id"])] == [("name", 1)]
    assert parquet.stat().st_mtime_ns == before


def test_a_graph_only_run_does_not_follow_a_curation_only_change_into_the_catalogue(repo, monkeypatch):
    """A DOCUMENTED LIMITATION (decision 9): the catalogue is derived from the
    registry, so it follows a curation-only change only when the structured
    store is in the run too. A `--store graph` run neither restores the
    registry nor projects the catalogue; the remedy is `artmind db catalogue`."""
    st_dir, base = _table_base(repo, monkeypatch)
    (st_dir / "banking" / "accounts.meta.json").write_text(_meta(grain="lookup"))
    _commit_all(repo, "db grain --set lookup")
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": base})
    calls = _patch_curation_track_b(monkeypatch)

    vs.sync(repo, store="graph")

    assert calls["registry_only"] == [] and calls["import"] == [] and calls["staged"] == []
    assert calls["catalogue"] == [] and calls["table_to_graph"] == []


def test_a_curation_only_change_for_a_table_with_no_parquet_here_restores_it_fully(repo, monkeypatch):
    st_dir, base = _table_base(repo, monkeypatch)
    (st_dir / "banking" / "accounts.meta.json").write_text(_meta(grain="lookup"))
    _commit_all(repo, "db grain --set lookup")
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": base})
    calls = _patch_curation_track_b(monkeypatch, parquet_exists=False)

    dry = vs.sync(repo, dry_run=True)
    vs.sync(repo)

    assert (calls["import"], calls["registry_only"]) == ([[("banking", "accounts")]], [])
    assert [(ro, csv) for ro, _, _, _, csv in calls["staged"]] == [(False, True)], "the full restore has its CSV"
    assert (dry["curated_tables"], dry["regenerate_tables"]) == (0, 1), "dry-run parity for the fallback"


def test_a_structured_only_run_never_projects_the_catalogue(repo, monkeypatch):
    st_dir, base = _table_base(repo, monkeypatch)
    (st_dir / "banking" / "accounts.meta.json").write_text(_meta(grain="lookup"))
    _commit_all(repo, "db grain --set lookup")
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_structured_commit": base})
    calls = _patch_curation_track_b(monkeypatch)

    vs.sync(repo, store="structured")

    assert calls["registry_only"] == [[("banking", "accounts")]]
    assert calls["catalogue"] == []


def _supersession_record(newer, older, scope="document"):
    from artmind import supersession_records

    return {"id": supersession_records.record_id(newer, older, scope), "newer_doc_id": newer,
            "older_doc_id": older, "scope": scope, "effective": None, "detected_by": "manual",
            "domains": ["banking"]}


def _synthesis(name):
    from artmind import synthesis_records
    from artmind.observations import entity_id

    key = (name, "RATE", "banking")
    return synthesis_records.record_from(key, {
        "id": entity_id(key), "text": "t", "observation_set_hash": "h", "observation_ids": [],
        "created_at": "t", "model": "m",
    })


def _committed_fingerprint(repo, kind, record_id):
    from artmind import curation_records

    return curation_records.fingerprint((repo / ".artmind" / "data" / "curation" / kind / f"{record_id}.json").read_bytes())


def _empty_curation_base(repo, monkeypatch):
    _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _patch_curation_dir(monkeypatch, repo)
    (repo / "a.txt").write_text("x")
    _commit_all(repo, "base")
    return vs.head_sha(repo)


def test_pending_work_counts_every_pre_record_and_reads_the_graph_only_for_the_conflicts(
    repo, monkeypatch, curation_graph
):
    """Lifecycle, supersession and synthesis records are pre-phase: a sync
    re-applies every one of them (so their keys rejoin the rebuild), so each
    is pending whatever the graph holds -- and the graph is not asked about
    them. Conflicts are post-phase: read once, in one query, and pending only
    while the graph's fingerprint differs."""
    from artmind import curation_records

    base = _empty_curation_base(repo, monkeypatch)
    lifecycle = [_lifecycle("docid-1"), _lifecycle("docid-2")]
    supersessions = [_supersession_record("d2", "d1"), _supersession_record("d3", "d2")]
    syntheses = [_synthesis("widget"), _synthesis("gadget")]
    for record in lifecycle:
        curation_records.write_record("lifecycle", record)
    for record in supersessions:
        curation_records.write_record("supersessions", record)
    for record in syntheses:
        curation_records.write_record("syntheses", record)
    fp_c1 = curation_records.write_record("conflicts", _conflict("c1"))
    curation_records.write_record("conflicts", _conflict("c2"))
    _commit_all(repo, "two records of each of four kinds")
    head = vs.head_sha(repo)
    # The graph already holds EVERY pre record at its committed fingerprint
    # (as after a sync whose union rebuild then failed), and one conflict.
    for kind, records in (("lifecycle", lifecycle), ("supersessions", supersessions), ("syntheses", syntheses)):
        curation_graph.kind_fingerprints[kind] = {r["id"]: _committed_fingerprint(repo, kind, r["id"]) for r in records}
    curation_graph.fingerprints = {"c1": fp_c1}

    pending = vs.pending_work(repo, head, vs.Bookmarks(graph=base, structured=head))

    assert (pending["graph"]["state"], pending["graph"]["curation"]) == ("behind", 7), "6 pre records + c2"
    assert curation_graph.reads == [("conflicts", ["c1", "c2"])], "one read, for the post kind only"
    assert "7 curation records" in vs.staleness_message(pending)

    curation_graph.reads.clear()
    curation_graph.fingerprints["c2"] = _committed_fingerprint(repo, "conflicts", "c2")

    pending = vs.pending_work(repo, head, vs.Bookmarks(graph=base, structured=head))

    assert pending["graph"]["curation"] == 6, "the applied conflicts drop out; the pre records stay pending"
    assert curation_graph.reads == [("conflicts", ["c1", "c2"])]


def test_pending_work_counts_a_removed_record_only_while_the_graph_holds_it(repo, monkeypatch, curation_graph):
    """A removal of any kind is pending only while the graph still holds the
    record -- one read per kind that has a removal, with exactly its ids."""
    from artmind import curation_records

    _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _patch_curation_dir(monkeypatch, repo)
    lifecycle = [_lifecycle("docid-1"), _lifecycle("docid-2")]
    supersessions = [_supersession_record("d2", "d1"), _supersession_record("d3", "d2")]
    syntheses = [_synthesis("widget"), _synthesis("gadget")]
    conflicts = [_conflict("c1"), _conflict("c2")]
    for kind, records in (("lifecycle", lifecycle), ("supersessions", supersessions),
                          ("syntheses", syntheses), ("conflicts", conflicts)):
        for record in records:
            curation_records.write_record(kind, record)
    (repo / "a.txt").write_text("x")
    _commit_all(repo, "two records of each of four kinds")
    base = vs.head_sha(repo)
    for kind, records in (("lifecycle", lifecycle), ("supersessions", supersessions),
                          ("syntheses", syntheses), ("conflicts", conflicts)):
        for record in records:
            curation_records.delete_record(kind, record["id"])
    _commit_all(repo, "all eight removed")
    head = vs.head_sha(repo)
    # The graph still holds the FIRST record of each kind, none of the second.
    curation_graph.fingerprints = {"c1": "f"}
    for kind, records in (("lifecycle", lifecycle), ("supersessions", supersessions), ("syntheses", syntheses)):
        curation_graph.kind_fingerprints[kind] = {records[0]["id"]: "f"}

    pending = vs.pending_work(repo, head, vs.Bookmarks(graph=base, structured=head))

    assert (pending["graph"]["state"], pending["graph"]["curation"]) == ("behind", 4)
    assert sorted(curation_graph.reads) == sorted([
        ("lifecycle", sorted(r["id"] for r in lifecycle)),
        ("supersessions", sorted(r["id"] for r in supersessions)),
        ("syntheses", sorted(r["id"] for r in syntheses)),
        ("conflicts", ["c1", "c2"]),
    ]), "one read per kind, with exactly that kind's ids"

    curation_graph.fingerprints.clear()
    for kind in ("lifecycle", "supersessions", "syntheses"):
        curation_graph.kind_fingerprints[kind].clear()

    pending = vs.pending_work(repo, head, vs.Bookmarks(graph=base, structured=head))

    assert (pending["graph"]["state"], pending["graph"]["curation"]) == ("current", 0)


def test_the_structured_range_is_split_too_when_the_stores_start_apart(repo, monkeypatch, graph):
    """The graph is already at HEAD; DuckDB is one curation commit behind."""
    st_dir, base = _table_base(repo, monkeypatch)
    (st_dir / "banking" / "accounts.meta.json").write_text(_meta(grain="lookup"))
    _commit_all(repo, "db grain --set lookup")
    head = vs.head_sha(repo)
    _synced_at(repo, graph, head, base)
    calls = _patch_curation_track_b(monkeypatch)

    result = vs.sync(repo)

    assert calls["registry_only"] == [[("banking", "accounts")]]
    assert calls["import"] == [] and calls["table_to_graph"] == []
    assert calls["catalogue"] == ["banking"]
    assert (result["curated_tables"], result["regenerated_tables"]) == (1, 0)


def test_the_catalogue_is_projected_once_per_restored_domain(repo, monkeypatch):
    tables = (("banking", "accounts"), ("banking", "loans"), ("retail", "orders"))
    st_dir, base = _table_base(repo, monkeypatch, tables=tables)
    for domain, table in tables[:2] + tables[2:]:
        (st_dir / domain / f"{table}.meta.json").write_text(_meta(grain="lookup", domain=domain, table=table))
    _commit_all(repo, "curate three tables in two domains")
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": base})
    calls = _patch_curation_track_b(monkeypatch)

    vs.sync(repo)

    assert sorted(calls["registry_only"][0]) == [("banking", "accounts"), ("banking", "loans"), ("retail", "orders")]
    assert calls["catalogue"] == ["banking", "retail"]


def test_a_domain_scoped_run_projects_only_that_domains_catalogue(repo, monkeypatch, graph):
    tables = (("banking", "accounts"), ("retail", "orders"))
    st_dir, base = _table_base(repo, monkeypatch, tables=tables)
    for domain, table in tables:
        (st_dir / domain / f"{table}.meta.json").write_text(_meta(grain="lookup", domain=domain, table=table))
    _commit_all(repo, "curate both")
    from artmind.vault import VaultLayout, write_state
    write_state(VaultLayout(repo), {"last_synced_commit": base})
    calls = _patch_curation_track_b(monkeypatch)

    vs.sync(repo, domains=["retail"])

    assert calls["registry_only"] == [[("retail", "orders")]]
    assert calls["catalogue"] == ["retail"]
    assert graph.bookmark_writes == [], "a domain-scoped run never advances a bookmark"


def test_a_failed_catalogue_projection_does_not_advance_the_bookmarks(repo, monkeypatch, graph):
    """The catalogue is derived from the registry rows just restored; if it
    cannot be projected the range must be retried, not stamped as applied."""
    st_dir, base = _table_base(repo, monkeypatch)
    (st_dir / "banking" / "accounts.meta.json").write_text(_meta(grain="lookup"))
    _commit_all(repo, "db grain --set lookup")
    _synced_at(repo, graph, base, base)
    graph.bookmark_writes.clear()
    _patch_curation_track_b(monkeypatch)

    def _boom(domain):
        raise RuntimeError("AuraDB unreachable")

    monkeypatch.setattr("artmind.structured.catalogue.project_catalogue", _boom)

    with pytest.raises(RuntimeError, match="AuraDB unreachable"):
        vs.sync(repo)

    assert graph.bookmark_writes == []
    assert _bookmarks(repo) == (base, base)


def _replay_setup(repo, monkeypatch, *, retire_at_base):
    """doc1 committed (retired at base when asked), then re-extracted; the
    state cursor sits at the first commit. Returns the base commit."""
    from artmind import curation_records
    from artmind.vault import VaultLayout, write_state

    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _patch_curation_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    if retire_at_base:
        curation_records.write_record("lifecycle", _lifecycle("docid-1"))
    _commit_all(repo, "doc1")
    base = vs.head_sha(repo)
    (kg_dir / "banking" / "doc1" / "observations.json").write_text('[{"id": "o2"}]')
    return kg_dir, base


def test_a_replayed_document_with_no_retirement_at_head_adds_no_curation(repo, monkeypatch, curation_graph):
    from artmind.vault import VaultLayout, write_state

    _, base = _replay_setup(repo, monkeypatch, retire_at_base=False)
    _commit_all(repo, "doc1 re-extracted")
    write_state(VaultLayout(repo), {"last_synced_commit": base})
    calls = _patch_ingest_and_projection(monkeypatch)

    result = vs.sync(repo)

    assert [Path(p).name for p, _ in calls["write_to_neo4j"]] == ["doc1"]
    assert result["curation"] == {}
    assert not [p for c, p in curation_graph.calls if "lifecycle_record" in c]


def test_a_retirement_changed_with_its_replayed_document_is_applied_once(repo, monkeypatch, curation_graph):
    from artmind import curation_records
    from artmind.vault import VaultLayout, write_state

    _, base = _replay_setup(repo, monkeypatch, retire_at_base=False)
    curation_records.write_record("lifecycle", _lifecycle("docid-1"))
    _commit_all(repo, "doc1 re-extracted and retired in one commit")
    write_state(VaultLayout(repo), {"last_synced_commit": base})
    _patch_ingest_and_projection(monkeypatch)

    result = vs.sync(repo)

    marks = [p for c, p in curation_graph.calls if "SET d.lifecycle_record = $id" in c]
    assert [p["doc_id"] for p in marks] == ["docid-1"], "the diff already names the record; the replay hook adds no second copy"
    assert result["curation"] == {"lifecycle": {"apply": 1, "remove": 0}}


def _two_retired_docs(repo, monkeypatch, *, second_domain="banking", re_extract=("doc1", "doc2")):
    """doc1 (banking) and doc2 are both retired at base, then the listed ones
    are re-extracted; the state cursor sits at the base commit."""
    from artmind import curation_records
    from artmind.vault import VaultLayout, write_state

    kg_dir = _patch_kg_dir(monkeypatch, repo)
    _patch_structured_text_dir(monkeypatch, repo)
    _patch_curation_dir(monkeypatch, repo)
    _write_doc_folder(kg_dir, "banking", "doc1", "docid-1")
    _write_doc_folder(kg_dir, second_domain, "doc2", "docid-2")
    curation_records.write_record("lifecycle", _lifecycle("docid-1"))
    curation_records.write_record("lifecycle", _lifecycle("docid-2", domain=second_domain))
    _commit_all(repo, "both retired")
    base = vs.head_sha(repo)
    for name in re_extract:
        folder = kg_dir / ("banking" if name == "doc1" else second_domain) / name
        (folder / "observations.json").write_text('[{"id": "o2"}]')
    _commit_all(repo, "re-extracted")
    write_state(VaultLayout(repo), {"last_synced_commit": base})


def test_a_retirement_is_not_re_applied_for_a_document_this_run_did_not_replay(repo, monkeypatch, curation_graph):
    _two_retired_docs(repo, monkeypatch, re_extract=("doc1",))
    calls = _patch_ingest_and_projection(monkeypatch)

    result = vs.sync(repo)

    assert [Path(p).name for p, _ in calls["write_to_neo4j"]] == ["doc1"]
    marks = [p for c, p in curation_graph.calls if "SET d.lifecycle_record = $id" in c]
    assert [p["doc_id"] for p in marks] == ["docid-1"], "docid-2 was not replayed, so its record stays untouched"
    assert result["curation"] == {"lifecycle": {"apply": 1, "remove": 0}}


def test_a_retirement_re_applied_after_a_replay_respects_the_domain_scope(repo, monkeypatch, curation_graph):
    _two_retired_docs(repo, monkeypatch, second_domain="legal")
    calls = _patch_ingest_and_projection(monkeypatch)

    result = vs.sync(repo, domains=["banking"])

    assert [Path(p).name for p, _ in calls["write_to_neo4j"]] == ["doc1"], "legal is out of scope"
    marks = [p for c, p in curation_graph.calls if "SET d.lifecycle_record = $id" in c]
    assert [p["doc_id"] for p in marks] == ["docid-1"], "the legal document's record is not applied under --domain banking"
    assert result["curation"] == {"lifecycle": {"apply": 1, "remove": 0}}


def test_a_scope_with_no_replayed_document_re_applies_nothing(repo, monkeypatch, curation_graph):
    _two_retired_docs(repo, monkeypatch, second_domain="legal")
    calls = _patch_ingest_and_projection(monkeypatch)

    result = vs.sync(repo, domains=["other"])

    assert calls["write_to_neo4j"] == []
    assert not [p for c, p in curation_graph.calls if "lifecycle_record" in c]
    assert result["curation"] == {}
