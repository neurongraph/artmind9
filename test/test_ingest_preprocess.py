"""The preprocess stage inside `_ingest_binary_derived` (spec 2026-12-05 §3, §7). Converter
stubbed, graph faked, provider stubbed; invented names and text only."""
import json
import subprocess
from contextlib import contextmanager
from pathlib import Path

import pytest
import yaml

import artmind.ingest as ing
import artmind.preprocess.llm_step as llm_step
import artmind.preprocess.names_step as names_step
import paths
from conftest import _fake_docling, _init_git_repo, stage_as_extracted

TRANSCRIPT = (
    "[00:00:01] Today Jonn and Marlo went to the market at 9.\n\n"
    "[00:01:10] Marlo bought 3 apples for Teodor.\n"
)
RECIPE = """\
name: voice-note
version: 1
applies_to: [audio]
steps:
  - id: names
    kind: names
  - id: clean
    kind: llm
    mode: per_paragraph
    prompt: clean.md
    check: {keep_numbers: true}
"""
SCHEMA = {"name": "journal", "entity_types": {"PERSON": {"kind": "occurrent", "identity": "name"}}}
ROWS = [{"name": "John", "entity_class": "PERSON", "aliases": [], "observations": 5}]


def _setup(root: Path, monkeypatch, *, bound: bool, suffix=".m4a", source: Path | None = None):
    """A vault, registry, schema dir, recipe dir and plan config under `root`."""
    vault = root / "vault"
    vault.mkdir(parents=True)
    _init_git_repo(vault)
    import artmind.db as db
    import artmind.document_identity as di
    import artmind.vault_git as vg

    for mod in (ing, di, vg):
        monkeypatch.setattr(mod, "ARTMIND_VAULT_DIR", vault)
    monkeypatch.setattr(db, "DB_PATH", vault / ".artmind" / "data" / "document_registry.db")
    data = vault / ".artmind" / "data"
    (data / "documents" / "originals").mkdir(parents=True)
    (data / "documents" / "markdowns").mkdir(parents=True)
    monkeypatch.setattr(ing, "ORIGINALS_DIR", data / "documents" / "originals")
    monkeypatch.setattr(ing, "MARKDOWNS_DIR", data / "documents" / "markdowns")
    monkeypatch.setattr(ing, "KG_DIR", data / "kg")

    schemas = root / "schemas"
    schemas.mkdir()
    schema = dict(SCHEMA, **({"preprocess": {"audio": "voice-note"}} if bound else {}))
    (schemas / "journal_schema.yaml").write_text(yaml.safe_dump(schema), encoding="utf-8")
    monkeypatch.setattr(paths, "DOMAIN_SCHEMAS_DIR", schemas)
    monkeypatch.setattr(ing, "DOMAIN_SCHEMAS_DIR", schemas)
    recipes = root / "preprocess"
    (recipes / "voice-note").mkdir(parents=True)
    (recipes / "voice-note" / "preprocess.yaml").write_text(RECIPE)
    (recipes / "voice-note" / "clean.md").write_text("Clean.\nTEXT:\n{text}")
    monkeypatch.setattr(paths, "DOMAIN_PREPROCESS_DIR", recipes)
    plan = root / "plan"
    plan.mkdir()
    (plan / "journal.yaml").write_text("name_corrections: {PERSON: {Marlo: Marlowe}}\n")
    monkeypatch.setattr(paths, "DOMAIN_PLAN_DIR", plan)
    monkeypatch.setattr(paths, "LOGS_DIR", root / "logs")

    if source is None:
        source = root / "incoming" / f"memo{suffix}"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"fake audio v1")
    return vault, source


@pytest.fixture
def graph(monkeypatch):
    calls = []

    @contextmanager
    def factory():
        class S:
            def run(self, cypher, **params):
                calls.append(params)

                class R:
                    def data(self):
                        return ROWS

                return R()

        yield S()

    monkeypatch.setattr(names_step, "_default_session_factory", factory)
    return calls


@pytest.fixture
def llm(monkeypatch):
    prompts = []

    def fake(model, prompt):
        prompts.append(prompt)
        return prompt.split("TEXT:\n", 1)[1].replace("went", "walked")

    monkeypatch.setattr(llm_step, "_preprocess_llm", fake)
    return prompts


def _body(result):
    return ing._parse_md_frontmatter(Path(result["registered_path"]).read_text())[1]


def _chunks(result):
    return Path(result["chunks_dir"])


def _tree(root: Path) -> dict:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_unbound_domain_is_byte_for_byte_unchanged(tmp_path, monkeypatch, graph, llm):
    """The same conversion with the stage's code path and with it removed writes identical
    files, and the stage reads no graph, calls no model and writes nothing."""
    monkeypatch.setattr(ing, "mint_artmind_id", lambda: "fixed-id")
    trees, results = [], []
    shared = tmp_path / "incoming" / "memo.m4a"
    shared.parent.mkdir()
    shared.write_bytes(b"fake audio v1")
    for label, stage in (("with", ing._preprocess_body), ("without", lambda *a, **k: None)):
        _, source = _setup(tmp_path / label, monkeypatch, bound=False, source=shared)
        monkeypatch.setattr(ing, "_preprocess_body", stage)
        monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling([TRANSCRIPT]))
        results.append(ing.ingest_file(source, "img", "journal", chunk_size=6000))
        trees.append(_tree(ing.MARKDOWNS_DIR))
    assert trees[0] == trees[1]
    volatile = {"sha256", "registered_path", "chunks_dir", "provenance", "baseline_folder"}
    assert {k: v for k, v in results[0].items() if k not in volatile} == \
           {k: v for k, v in results[1].items() if k not in volatile}
    assert "preprocess" not in results[0]
    assert graph == [] and llm == []
    assert not any(name.endswith(("raw.md", "preprocess.json")) for name in trees[0])
    assert _body(results[0]) == TRANSCRIPT


def test_bound_domain_prepares_the_body(tmp_path, monkeypatch, graph, llm):
    _, source = _setup(tmp_path, monkeypatch, bound=True)
    monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling([TRANSCRIPT]))
    r = ing.ingest_file(source, "img", "journal", chunk_size=6000)

    prepared = TRANSCRIPT.replace("Marlo", "Marlowe").replace("went", "walked")
    assert r["status"] == "ok" and _body(r) == prepared
    assert (_chunks(r) / "raw.md").read_text() == TRANSCRIPT
    sidecar = json.loads((_chunks(r) / "conversion.json").read_text())
    block = sidecar["preprocess"]
    assert block["recipe"] == "voice-note" and block["version"] == 1
    assert [s["id"] for s in block["steps"]] == ["names", "clean"]
    assert "Marlo" not in json.dumps(block)
    details = json.loads((_chunks(r) / "preprocess.json").read_text())
    assert [c["from"] for c in details["corrections"]] == ["Marlo", "Marlo"]
    assert [p["heard"] for p in details["proposals"]] == ["Jonn"]
    assert r["preprocess"] == {"recipe": "voice-note", "steps": 2, "corrections": 2, "proposals": 1,
                               "fell_back": []}
    assert graph[0]["domain"] == "journal"
    # the chunks are cut from the prepared body
    chunk = (_chunks(r) / "chunk_001.md").read_text()
    assert "Marlowe" in chunk and "walked" in chunk


def test_unchanged_reingest_is_a_no_op(tmp_path, monkeypatch, graph, llm):
    _, source = _setup(tmp_path, monkeypatch, bound=True)
    monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling([TRANSCRIPT]))
    r1 = ing.ingest_file(source, "img", "journal", chunk_size=6000)
    stage_as_extracted(ing.KG_DIR, r1, domain="journal")
    calls = len(llm)
    r2 = ing.ingest_file(source, "img", "journal", chunk_size=6000)
    assert r2["tier"] == "no_op" and len(llm) == calls


def test_changed_source_same_prepared_body_keeps_the_version(tmp_path, monkeypatch, graph, llm):
    _, source = _setup(tmp_path, monkeypatch, bound=True)
    monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling([TRANSCRIPT, TRANSCRIPT]))
    r1 = ing.ingest_file(source, "img", "journal", chunk_size=6000)
    stage_as_extracted(ing.KG_DIR, r1, domain="journal")
    source.write_bytes(b"fake audio v2, same words")
    calls = len(llm)
    r2 = ing.ingest_file(source, "img", "journal", chunk_size=6000)
    assert r2["version"] == r1["version"]
    assert len(llm) == calls  # every answer came from the cache


def test_reextract_runs_no_stage_and_keeps_the_record(tmp_path, monkeypatch, graph, llm):
    _, source = _setup(tmp_path, monkeypatch, bound=True)
    monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling([TRANSCRIPT]))
    r1 = ing.ingest_file(source, "img", "journal", chunk_size=6000)
    stage_as_extracted(ing.KG_DIR, r1, domain="journal")
    before_body = _body(r1)
    block = json.loads((_chunks(r1) / "conversion.json").read_text())["preprocess"]

    monkeypatch.setattr(ing, "_preprocess_body", lambda *a, **k: pytest.fail("no stage on --reextract"))
    monkeypatch.setattr(ing, "_convert_binary_via_docling", lambda *a, **k: pytest.fail("no conversion"))
    n_graph, n_llm = len(graph), len(llm)
    r2 = ing.ingest_file(source, "img", "journal", chunk_size=6000, reextract=True)
    assert r2["tier"] == "content" and r2["reextract"] is True
    assert _body(r2) == before_body and r2["version"] == r1["version"]
    assert json.loads((_chunks(r2) / "conversion.json").read_text())["preprocess"] == block
    assert (_chunks(r2) / "raw.md").read_text() == TRANSCRIPT
    assert len(graph) == n_graph and len(llm) == n_llm


def test_docx_reextract_runs_the_stage_from_cache(tmp_path, monkeypatch, graph, llm):
    _, source = _setup(tmp_path, monkeypatch, bound=True, suffix=".docx")
    f = paths.DOMAIN_SCHEMAS_DIR / "journal_schema.yaml"
    f.write_text(yaml.safe_dump(dict(SCHEMA, preprocess={"docx": "voice-note"})))
    rf = paths.DOMAIN_PREPROCESS_DIR / "voice-note" / "preprocess.yaml"
    rf.write_text(RECIPE.replace("[audio]", "[audio, docx]"))
    monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling([TRANSCRIPT, TRANSCRIPT]))
    r1 = ing.ingest_file(source, "img", "journal", chunk_size=6000)
    stage_as_extracted(ing.KG_DIR, r1, domain="journal")
    calls = len(llm)
    r2 = ing.ingest_file(source, "img", "journal", chunk_size=6000, reextract=True)
    assert _body(r2) == _body(r1) and r2["version"] == r1["version"]
    assert len(llm) == calls


def test_missing_recipe_keeps_the_raw_body(tmp_path, monkeypatch, graph, llm):
    import shutil

    _, source = _setup(tmp_path, monkeypatch, bound=True)
    shutil.rmtree(paths.DOMAIN_PREPROCESS_DIR / "voice-note")
    monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling([TRANSCRIPT]))
    r = ing.ingest_file(source, "img", "journal", chunk_size=6000)
    assert r["status"] == "ok" and _body(r) == TRANSCRIPT
    block = json.loads((_chunks(r) / "conversion.json").read_text())["preprocess"]
    assert block["recipe"] == "voice-note" and "no preprocess recipe" in block["error"]
    assert r["preprocess"]["error"] == block["error"]
    assert (_chunks(r) / "raw.md").read_text() == TRANSCRIPT


def test_raw_and_details_survive_persist_chunks(tmp_path, monkeypatch, graph, llm):
    _, source = _setup(tmp_path, monkeypatch, bound=True)
    monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling([TRANSCRIPT]))
    r = ing.ingest_file(source, "img", "journal", chunk_size=6000)
    ing._persist_chunks([], _chunks(r), body="")
    assert (_chunks(r) / "raw.md").is_file() and (_chunks(r) / "preprocess.json").is_file()


def test_job_file_row_carries_the_summary(tmp_path, monkeypatch):
    import artmind.db as db
    from artmind import jobs

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "registry.db")
    job_id = jobs._create_job(["a.m4a", "b.pdf"], "journal")
    summary = {"recipe": "voice-note", "steps": 2, "corrections": 1, "proposals": 0, "fell_back": ["clean"]}
    jobs._update_job_file_status(job_id, "a.m4a", preprocess=summary)
    files = {f["filename"]: f for f in jobs._get_job_status(job_id)["files"]}
    assert files["a.m4a"]["preprocess"] == summary
    assert "preprocess" not in files["b.pdf"]
    active = {f["filename"]: f for f in jobs._fetch_active_jobs()[0]["files"]}
    assert active["a.m4a"]["preprocess"] == summary


def test_reextract_of_a_whisper_transcript_never_runs_hex(tmp_path, monkeypatch, graph, llm):
    """A recording converted before hex (a stamped v2 transcript and its record) is
    re-extracted from that stored body: hex never runs, the body and record stay."""
    import artmind.audio_convert as ac

    _, source = _setup(tmp_path, monkeypatch, bound=False)
    v2_record = {"asr_version": 2, "asr_model": "turbo", "segments": 2, "flagged": []}

    def whisper_era(dest_path, image_model, **kwargs):
        return TRANSCRIPT, {"conversion": dict(v2_record)}

    monkeypatch.setattr(ing, "_convert_binary_via_docling", whisper_era)
    r1 = ing.ingest_file(source, "img", "journal", chunk_size=6000)
    stage_as_extracted(ing.KG_DIR, r1, domain="journal")

    monkeypatch.setattr(ing, "_convert_binary_via_docling", lambda *a, **k: pytest.fail("no conversion"))
    monkeypatch.setattr(ac, "run_hex", lambda *a, **k: pytest.fail("hex must not run on --reextract"))
    r2 = ing.ingest_file(source, "img", "journal", chunk_size=6000, reextract=True)
    assert r2["reextract"] is True and r2["version"] == r1["version"]
    assert _body(r2) == TRANSCRIPT
    assert json.loads((_chunks(r2) / "conversion.json").read_text())["conversion"] == v2_record
