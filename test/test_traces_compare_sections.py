"""`traces compare`: sections of the questions file, and baselines read from another vault's registry."""
import json

import pytest
from click.testing import CliRunner

from artmind import benchmark
from artmind.cli import cli
from test_traces_compare import _isolated_db, _run  # noqa: F401

SECTIONED = """# Alpha group
## Q01
**Question:** invented question 1?
**Evaluation comment:** Must: one

## Q02
**Question:** invented question 2?

# Beta group
## Q03
**Question:** invented question 3?
"""


def test_question_sections_h1_over_questions():
    got = benchmark.question_sections(SECTIONED)
    assert got == {"invented question 1?": "Alpha group", "invented question 2?": "Alpha group",
                   "invented question 3?": "Beta group"}


def test_question_sections_none_means_all():
    got = benchmark.question_sections("## Q01\n**Question:** invented question 1?\n")
    assert got == {"invented question 1?": "(all)"}


def test_h2_section_over_h2_questions_is_not_a_question():
    text = "## Group\n\n## Q01\n**Question:** invented question 1?\n"
    assert benchmark.question_sections(text) == {"invented question 1?": "Group"}


def _rate(run_id, ratings):
    from artmind.traces import store

    for i, r in ratings.items():
        store.add_feedback(f"{run_id}-{i}", r)


def test_sections_count_bands_per_section(tmp_path, monkeypatch):
    monkeypatch.setattr("artmind.cli.LOGS_DIR", tmp_path / "logs")
    q = tmp_path / "q.md"
    q.write_text(SECTIONED)
    a = _run("a", "classic", ["x1", "x2", "x3"], ratings={1: "good", 2: "wrong", 3: "good"})
    d = _run("d", "classic", ["y1", "y2", "y3"], ratings={1: "good", 2: "good", 3: "partial"})
    v = _run("v", "classic", ["z1", "z2", "z3"], ratings={1: "wrong", 3: "good"})
    res = CliRunner().invoke(cli, ["traces", "compare", "--baseline", f"{a},{d}", "--variant", v,
                                   "--questions", str(q), "--compact"])
    assert res.exit_code == 0, res.output
    sections = json.loads(res.stdout)["sections"]
    assert [s["section"] for s in sections] == ["Alpha group", "Beta group"]
    alpha, beta = sections
    assert alpha["questions"] == 2 and beta["questions"] == 1
    assert alpha["baseline"] == {"good": 3, "partial": 0, "wrong": 1, "unrated": 0}
    assert alpha["variant"] == {"good": 0, "partial": 0, "wrong": 1, "unrated": 1}
    assert beta["baseline"]["good"] == 1 and beta["baseline"]["partial"] == 1
    assert "Must: one" not in res.stdout and "invented question" not in res.stdout


def test_no_questions_file_gives_one_all_section(tmp_path, monkeypatch):
    monkeypatch.setattr("artmind.cli.LOGS_DIR", tmp_path / "logs")
    a = _run("a", "classic", ["x1", "x2"])
    d = _run("d", "classic", ["y1", "y2"])
    out = json.loads(CliRunner().invoke(cli, ["traces", "compare", "--baseline", f"{a},{d}", "--compact"]).stdout)
    assert [s["section"] for s in out["sections"]] == ["(all)"] and out["sections"][0]["questions"] == 2
    assert out["sections"][0]["variant"] is None


def _make_vault(root):
    (root / ".artmind" / "data").mkdir(parents=True)
    (root / ".artmind" / "vault.yaml").write_text("vault_id: x\n")
    return root


def test_baseline_vault_reads_runs_from_the_other_registry(tmp_path, monkeypatch):
    import artmind.db as db

    monkeypatch.setattr("artmind.cli.LOGS_DIR", tmp_path / "logs")
    old = _make_vault(tmp_path / "old")
    monkeypatch.setattr(db, "DB_PATH", old / ".artmind" / "data" / "document_registry.db")
    a = _run("a", "classic", ["old a1", "old a2"], ratings={1: "good"})
    b = _run("b", "classic", ["old b1", "old b2"])
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "new.db")
    v = _run("v", "p2-1", ["new v1", "new v2"], ratings={2: "good"})
    q = tmp_path / "q.md"
    q.write_text(SECTIONED)

    # without the flag the baseline ids do not exist in this vault
    miss = CliRunner().invoke(cli, ["traces", "compare", "--baseline", f"{a},{b}", "--variant", v])
    assert miss.exit_code == 1

    res = CliRunner().invoke(cli, ["traces", "compare", "--baseline", f"{a},{b}", "--baselineVault", str(old),
                                   "--variant", v, "--questions", str(q), "--compact"])
    assert res.exit_code == 0, res.output
    out = json.loads(res.stdout)
    assert out["runs"] == [a, b, v]
    assert out["measures"][0]["ratings"]["good"] == 1
    alpha = out["sections"][0]
    # paired by text across the two registries: both runs asked questions 1 and 2
    assert alpha["questions"] == 2 and alpha["baseline"]["good"] == 1 and alpha["variant"]["good"] == 1
    assert out["warnings"] == []
    assert (old / ".artmind" / "data" / "document_registry.db").exists()


def test_baseline_vault_must_be_a_vault_with_a_registry(tmp_path):
    bad = tmp_path / "nope"
    bad.mkdir()
    res = CliRunner().invoke(cli, ["traces", "compare", "--baseline", "a,b", "--baselineVault", str(bad)])
    assert res.exit_code == 1 and "not an artmind vault" in res.output
    empty = _make_vault(tmp_path / "empty")
    res = CliRunner().invoke(cli, ["traces", "compare", "--baseline", "a,b", "--baselineVault", str(empty)])
    assert res.exit_code == 1 and "no registry database" in res.output


def test_baseline_registry_without_trace_tables_degrades_with_a_warning(tmp_path, monkeypatch):
    import sqlite3

    import artmind.db as db

    monkeypatch.setattr("artmind.cli.LOGS_DIR", tmp_path / "logs")
    old = _make_vault(tmp_path / "old")
    path = old / ".artmind" / "data" / "document_registry.db"
    monkeypatch.setattr(db, "DB_PATH", path)
    a = _run("a", "classic", ["old a1"])
    b = _run("b", "classic", ["old b1"])
    conn = sqlite3.connect(path)
    conn.execute("DROP TABLE trace_spans")
    conn.execute("DROP TABLE trace_feedback")
    conn.commit()
    conn.close()
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "new.db")
    res = CliRunner().invoke(cli, ["traces", "compare", "--baseline", f"{a},{b}", "--baselineVault", str(old),
                                   "--compact"])
    assert res.exit_code == 0, res.output
    out = json.loads(res.stdout)
    assert any("no trace tables" in w for w in out["warnings"])
    assert out["measures"][0]["answered"] == 1
