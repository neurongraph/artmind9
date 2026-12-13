"""`benchmark run --dryRun`: parses, plans, creates no run and calls no agent (tier 1)."""
import json

import pytest
from click.testing import CliRunner

from _dry_run import assert_effect_shape
from artmind.cli import cli
from test_traces_compare import _isolated_db  # noqa: F401  (autouse registry in tmp_path)

QUESTIONS = """# Section one
## Q01
**Question:** invented alpha question?
**Evaluation comment:** Must: a

# Section two
## Q02
**Question:** invented beta question?
**Evaluation comment:** Must: b
"""


def _count(table):
    from artmind.db import _get_db

    conn = _get_db()
    try:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        conn.close()


def test_dry_run_writes_nothing_and_reports_agent_turns(tmp_path, monkeypatch):
    from artmind import benchmark

    qfile = tmp_path / "q.md"
    qfile.write_text(QUESTIONS)
    called = []
    monkeypatch.setattr(benchmark, "run_headless", lambda rid: called.append(rid))
    before = (_count("benchmark_runs"), _count("benchmark_questions"))

    res = CliRunner().invoke(cli, ["benchmark", "run", "--questions", str(qfile), "--runs", "3", "--dryRun",
                                   "--compact"])

    assert res.exit_code == 0, res.output
    out = json.loads(res.stdout)
    assert out["dry_run"] is True and out["questions"] == 2
    assert_effect_shape(out["effect"], llm_calls=6)
    assert out["effect"]["llm"]["est_cost_usd"] is None and out["note"]
    assert (_count("benchmark_runs"), _count("benchmark_questions")) == before
    assert called == []


def test_runs_is_bounded(tmp_path):
    qfile = tmp_path / "q.md"
    qfile.write_text(QUESTIONS)
    res = CliRunner().invoke(cli, ["benchmark", "run", "--questions", str(qfile), "--runs", "6", "--dryRun"])
    assert res.exit_code == 2
