"""`artmind benchmark run|list`: invented questions, a stubbed agent runner, a temp registry."""
import json

from click.testing import CliRunner

from artmind import benchmark
from artmind.cli import cli
from test_traces_compare import _isolated_db  # noqa: F401  (autouse registry in tmp_path)

QUESTIONS = """## Q01
**Question:** invented alpha question?

## Q02
**Question:** invented beta question?
"""


def _invoke(*args):
    return CliRunner().invoke(cli, ["benchmark", *args, "--compact"])


def test_run_creates_n_runs_and_calls_the_runner_with_each_id(tmp_path, monkeypatch):
    qfile = tmp_path / "q.md"
    qfile.write_text(QUESTIONS)
    seen = []

    def runner(run_id):
        seen.append((run_id, benchmark._get_benchmark_run(run_id)["status"]))
        benchmark._update_benchmark_question(run_id, 1, status="completed", duration_s=2.0, cost_usd=0.5)
        benchmark._update_benchmark_question(run_id, 2, status="completed", duration_s=3.0, cost_usd=0.25)
        benchmark._update_benchmark_run(run_id, status="completed", processed_count=2)

    monkeypatch.setattr(benchmark, "run_headless", runner)
    res = _invoke("run", "--questions", str(qfile), "--runs", "2", "--domain", "d", "--name", "n")

    assert res.exit_code == 0, res.output
    out = json.loads(res.stdout)
    assert [rid for rid, _ in seen] == out["run_ids"] and len(set(out["run_ids"])) == 2
    assert all(status == "queued" for _, status in seen)
    assert [r["run_id"] for r in out["runs"]] == out["run_ids"]
    assert out["runs"][0] == {"run_id": out["run_ids"][0], "status": "completed", "question_count": 2,
                              "processed_count": 2, "duration_s": 5.0, "cost_usd": 0.75}
    run = benchmark._get_benchmark_run(out["run_ids"][1])
    assert run["domain_hint"] == "d" and run["name"] == "n" and run["contract"] == "classic"
    assert out["effect"]["llm"]["calls"] == 4 and "dry_run" not in out


def test_run_refuses_while_another_run_is_active(tmp_path, monkeypatch):
    qfile = tmp_path / "q.md"
    qfile.write_text(QUESTIONS)
    qs = benchmark._parse_questions(QUESTIONS)
    active = benchmark._create_benchmark_run("/tmp/x.md", qs)  # status queued
    called = []
    monkeypatch.setattr(benchmark, "run_headless", lambda rid: called.append(rid))

    res = _invoke("run", "--questions", str(qfile))

    assert res.exit_code == 1 and active[:8] in res.output
    assert called == [] and len(benchmark._list_benchmark_runs()) == 1


def test_run_refuses_an_unknown_contract_skill(tmp_path):
    qfile = tmp_path / "q.md"
    qfile.write_text(QUESTIONS)
    res = _invoke("run", "--questions", str(qfile), "--contract", "no-such-variant")
    assert res.exit_code == 1 and "artmind-query-no-such-variant" in res.output


def test_list_is_newest_first_and_capped(tmp_path):
    qs = benchmark._parse_questions(QUESTIONS)
    ids = [benchmark._create_benchmark_run(f"/tmp/{i}.md", qs, name=f"r{i}") for i in range(3)]
    benchmark._update_benchmark_run(ids[0], status="completed", processed_count=2)

    out = json.loads(_invoke("list", "--limit", "2").stdout)

    assert out["rows_total"] == 3 and out["truncated"] is True and len(out["rows"]) == 2
    assert out["rows"][0]["run_id"] == ids[2]
    assert set(out["rows"][0]) == {"run_id", "name", "queued_at", "status", "question_count",
                                   "processed_count", "contract", "backend"}
    all_rows = json.loads(_invoke("list").stdout)
    assert all_rows["truncated"] is False and {r["status"] for r in all_rows["rows"]} == {"queued", "completed"}
