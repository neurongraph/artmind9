# test/test_extraction_runner.py
import json

import pytest

from artmind.extraction_check import runner
from artmind.extraction_check.sample import text_sha

TEXT = "Dana Ortiz restarted the Acme Ledger batch on 3 March 2026. " * 5


def _row(cid="c1", text=TEXT, entities=None):
    return {"chunk_id": cid, "doc_id": "d1", "domain": "ops", "folder": "/unused", "text": text,
            "text_sha": text_sha(text),
            "neighbourhood": {"entities": entities if entities is not None else
                              [{"name": "Dana Ortiz", "entity_class": "PERSON"}], "relationships": []}}


JUDGED = {"claims": [{"claim": "Dana Ortiz restarted the batch", "recovered": "yes",
                      "role": {"present": True, "recovered": True},
                      "date": {"present": True, "recovered": False}}]}


class FakeLLM:
    def __init__(self, fail_on=None):
        self.prompts, self.fail_on = [], fail_on

    def __call__(self, prompt):
        self.prompts.append(prompt)
        if self.fail_on and self.fail_on in prompt:
            raise RuntimeError("provider down")
        if "never saw the passage" in prompt:
            return json.dumps({"claims": ["Dana Ortiz restarted a batch."]})
        return json.dumps(JUDGED)


def test_two_calls_per_chunk_and_the_writer_never_sees_the_text(tmp_path):
    llm = FakeLLM()
    run = runner.run_check([_row()], llm=llm, model="m1", cache_dir=tmp_path / "cache")

    writer, judge = llm.prompts
    assert "restarted the Acme Ledger" not in writer and 'PERSON "Dana Ortiz"' in writer
    assert "restarted the Acme Ledger" in judge and "1. Dana Ortiz restarted a batch." in judge
    chunk = run["chunks"][0]
    assert chunk["chunk_id"] == "c1" and chunk["text_sha"] == text_sha(TEXT) and chunk["facts"] == 1
    assert chunk["claims_share"] == 1.0 and chunk["roles_share"] == 1.0 and chunk["dates_share"] == 0.0
    assert chunk["written"] == ["Dana Ortiz restarted a batch."] and chunk["judged"][0]["recovered"] == "yes"
    assert run["summary"]["claims"] == 1.0 and run["model"] == "m1"
    assert run["prompt_version"] == 1


def test_answers_are_cached_by_prompt_and_model(tmp_path):
    first = FakeLLM()
    runner.run_check([_row()], llm=first, model="m1", cache_dir=tmp_path / "cache")
    again = FakeLLM()
    runner.run_check([_row()], llm=again, model="m1", cache_dir=tmp_path / "cache")
    other = FakeLLM()
    runner.run_check([_row()], llm=other, model="m2", cache_dir=tmp_path / "cache")
    assert len(first.prompts) == 2 and again.prompts == [] and len(other.prompts) == 2


def test_a_failed_call_fails_the_chunk_not_the_run(tmp_path):
    llm = FakeLLM(fail_on="never saw the passage")
    run = runner.run_check([_row("c1"), _row("c2", text=TEXT + "x")], llm=llm, model="m",
                           cache_dir=tmp_path / "cache")
    assert [c.get("failed") for c in run["chunks"]] == ["writer: provider down", "writer: provider down"]
    assert run["summary"]["failed"] == 2 and run["summary"]["claims"] is None


def test_an_unparseable_judge_answer_fails_the_chunk(tmp_path):
    def llm(prompt):
        return json.dumps({"claims": ["x"]}) if "never saw the passage" in prompt else "no json at all"
    run = runner.run_check([_row()], llm=llm, model="m", cache_dir=tmp_path / "cache")
    assert run["chunks"][0]["failed"].startswith("judge:")


def test_nothing_extracted_still_asks_the_judge(tmp_path):
    llm = FakeLLM()
    runner.run_check([_row(entities=[])], llm=llm, model="m", cache_dir=tmp_path / "cache")
    assert len(llm.prompts) == 1 and "(none)" in llm.prompts[0]


def test_plan_counts_uncached_calls_and_cost(tmp_path):
    rows = [_row("c1"), _row("c2", text=TEXT + "y")]
    plan = runner.plan_check(rows, model="m1", cache_dir=tmp_path / "cache")
    assert plan == {"calls": 4, "model": "m1", "est_cost_usd": plan["est_cost_usd"],
                    "note": "judge calls are counted as uncached: their prompt depends on the writer's answer"}
    assert plan["est_cost_usd"] > 0


def test_write_load_and_compare_runs(tmp_path):
    before = {"summary": {"claims": 0.5, "roles": None, "dates": 0.4, "chunks_scored": 2}}
    after = {"summary": {"claims": 0.75, "roles": 0.6, "dates": 0.4, "chunks_scored": 3}}
    path = runner.write_run(after, tmp_path)
    assert path.parent == tmp_path and runner.load_run(path) == after
    assert runner.compare_runs(before, after) == {"claims": 0.25, "roles": None, "dates": 0.0}
    with pytest.raises(ValueError):
        runner.load_run(tmp_path / "missing.json")


def test_sample_shas_of_a_run(tmp_path):
    path = runner.write_run({"chunks": [{"text_sha": "a"}, {"text_sha": "b"}, {}]}, tmp_path)
    assert runner.sample_shas(runner.load_run(path)) == {"a", "b"}
