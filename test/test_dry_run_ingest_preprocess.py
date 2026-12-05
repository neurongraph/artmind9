"""`ingest preprocess --dryRun`: plans from the kept raw text; prepares, writes and calls nothing."""
import json

from click.testing import CliRunner

import artmind.ingest as ing
from _dry_run import assert_effect_shape
from artmind.cli import cli
from test_ingest_preprocess import _setup, graph, llm  # noqa: F401
from test_ingest_preprocess_cmd import _ingest, extracted  # noqa: F401


def _run(*args):
    r = CliRunner().invoke(cli, ["ingest", "preprocess", "--domain", "journal", *args, "--compact"])
    assert r.exit_code == 0, r.output
    return json.loads(r.stdout.strip().splitlines()[-1])


def _tree(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_dry_run_changes_nothing_and_matches_the_real_effect(tmp_path, monkeypatch, graph, llm, extracted):
    _, source = _setup(tmp_path, monkeypatch, bound=True)
    r1 = _ingest(source, monkeypatch)
    from artmind import domain_config

    domain_config.write_name_correction("journal", "Jonn", "John", "PERSON")
    before = _tree(ing.MARKDOWNS_DIR)
    n_llm, n_graph = len(llm), len(graph)
    monkeypatch.setattr(ing, "_preprocess_body", lambda *a, **k: (_ for _ in ()).throw(AssertionError("ran")))

    dry = _run("--dryRun")

    assert _tree(ing.MARKDOWNS_DIR) == before
    assert len(llm) == n_llm and len(graph) == n_graph and extracted == []
    assert dry["dry_run"] is True
    path = r1["provenance"]["source_path"]
    assert dry["documents"] == [{"path": path, "domain": "journal", "recipe": "voice-note", "raw": "kept",
                                 "reason": None, "preprocess_calls": 2, "chunks": 1}]
    # 2 preprocess calls (two paragraphs) + one chunk's extraction upper bound (3 steps + 1 summary)
    assert_effect_shape(dry["effect"], llm_calls=2 + 4)
    assert dry["effect"]["changes"] == [{"kind": "document_reprepare", "count": 1, "sample": [path]}]
    assert "configured provider" in dry["effect"]["summary"]
    assert dry["effect"]["reversible"] is False and dry["effect"]["travels"] is True


def test_real_run_effect_equals_the_dry_run(tmp_path, monkeypatch, graph, llm, extracted):
    _, source = _setup(tmp_path, monkeypatch, bound=True)
    _ingest(source, monkeypatch)
    from artmind import domain_config

    domain_config.write_name_correction("journal", "Jonn", "John", "PERSON")
    dry = _run("--dryRun")
    real = _run()
    assert real["effect"] == dry["effect"]
    assert len(real["prepared"]) == 1 and len(extracted) == 1
