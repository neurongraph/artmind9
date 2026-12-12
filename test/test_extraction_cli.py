# test/test_extraction_cli.py
import json

import paths
from click.testing import CliRunner

from artmind import cli_conventions as cc
from artmind.cli import cli
from artmind.extraction_check import runner

TEXT = ("Dana Ortiz restarted the Acme Ledger batch on 3 March 2026 after the overnight run failed. "
        "Lee Park signed off the rerun the same morning. ") * 2


def _vault(tmp_path, monkeypatch):
    kg, logs = tmp_path / "kg", tmp_path / "logs"
    d = kg / "ops" / "a~1"
    d.mkdir(parents=True)
    (d / "chunks.json").write_text(json.dumps([{"id": "c1", "doc_id": "d1", "text": TEXT}]))
    (d / "observations.json").write_text(json.dumps([{"chunk_id": "c1", "name": "Dana Ortiz",
                                                       "entity_class": "PERSON"}]))
    (d / "relationships.json").write_text("[]")
    (d / "document.json").write_text("{}")
    dl = logs / "extraction-debug" / "ops" / "a~1"
    dl.mkdir(parents=True)
    (dl / "drops.json").write_text(json.dumps({"counts": {"bad_link": 1},
                                               "items": [{"reason": "bad_link", "item": "C4"}]}))
    monkeypatch.setattr(paths, "KG_DIR", kg)
    monkeypatch.setattr(paths, "LOGS_DIR", logs)
    monkeypatch.setattr("artmind.extraction_check.drops.extraction_mode_of", lambda d: "linking")
    monkeypatch.setattr("artmind.extraction_check.sample._graph_extraction", lambda d: True)
    return logs


def _invoke(args):
    out = CliRunner().invoke(cli, ["extraction", *args, "--compact"])
    assert out.exit_code == 0, out.output
    return json.loads(out.output)


def test_drops_reports_the_summary_in_the_envelope(tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    payload = _invoke(["drops", "--domain", "ops"])
    assert list(payload)[:3] == ["command", "warnings", "next"]
    assert payload["command"] == "extraction drops"
    assert payload["reasons"][0]["reason"] == "bad_link" and "samples" not in payload["reasons"][0]
    assert payload["over_threshold"] == ["bad_link"]  # 1 of 2 items
    assert any("bad_link" in w for w in payload["warnings"])


def test_drops_samples(tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    payload = _invoke(["drops", "--domain", "ops", "--samples", "3"])
    assert payload["reasons"][0]["samples"] == [{"folder": "a~1", "item": "C4"}]


def test_check_dry_run_makes_no_call_and_writes_nothing(tmp_path, monkeypatch):
    logs = _vault(tmp_path, monkeypatch)
    monkeypatch.setattr(runner, "default_llm", lambda model: (_ for _ in ()).throw(AssertionError("LLM")))
    monkeypatch.setattr("artmind.cli._extraction_check_model", lambda: "m1")
    payload = _invoke(["check", "--domain", "ops", "--sample", "5", "--dryRun"])
    assert payload["dry_run"] is True
    assert payload["sample"] == {"requested": 5, "eligible": 1, "chunks": 1}
    assert payload["chunks"] == [{"chunk_id": "c1", "doc_id": "d1", "domain": "ops", "facts": 1}]
    assert payload["llm"]["calls"] == 2 and payload["llm"]["model"] == "m1"
    assert not (logs / "extraction-check").exists() and not (logs / "extraction-check-cache").exists()
    assert any("chunk text" in w for w in payload["warnings"])


def test_check_runs_writes_a_private_run_and_prints_no_claims(tmp_path, monkeypatch):
    logs = _vault(tmp_path, monkeypatch)
    calls = []

    def llm(prompt):
        calls.append(prompt)
        if "never saw the passage" in prompt:
            return json.dumps({"claims": ["Dana Ortiz restarted a batch."]})
        return json.dumps({"claims": [{"claim": "Dana Ortiz restarted the batch", "recovered": "yes"}]})

    monkeypatch.setattr(runner, "default_llm", lambda model: llm)
    monkeypatch.setattr("artmind.cli._extraction_check_model", lambda: "m1")
    payload = _invoke(["check", "--domain", "ops", "--sample", "5"])

    assert len(calls) == 2
    assert payload["summary"]["claims"] == 1.0
    assert payload["chunks"][0]["chunk_id"] == "c1" and "written" not in payload["chunks"][0]
    assert "judged" not in payload["chunks"][0]
    assert "Dana Ortiz" not in json.dumps(payload)  # no claim text on stdout
    assert payload["drops"]["reasons"][0]["reason"] == "bad_link"
    run = json.loads(open(payload["run"]).read())
    assert run["chunks"][0]["written"] == ["Dana Ortiz restarted a batch."]
    assert run["domain"] == "ops" and run["seed"] == 0
    assert payload["run"].startswith(str(logs / "extraction-check"))


def test_check_sample_from_and_compare(tmp_path, monkeypatch):
    logs = _vault(tmp_path, monkeypatch)
    earlier = runner.write_run({"summary": {"claims": 0.5, "roles": None, "dates": None},
                                "chunks": [{"text_sha": "not-this-one"}]}, logs / "old")
    monkeypatch.setattr("artmind.cli._extraction_check_model", lambda: "m1")
    payload = _invoke(["check", "--domain", "ops", "--sampleFrom", str(earlier), "--dryRun"])
    assert payload["sample"]["chunks"] == 0
    assert any("no chunk" in w for w in payload["warnings"])


def test_check_rejects_a_bad_sample_size(tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    out = CliRunner().invoke(cli, ["extraction", "check", "--domain", "ops", "--sample", "0"])
    assert out.exit_code == 2


def test_extraction_commands_are_not_write_commands():
    assert "extraction check" not in cc.WRITE_COMMANDS and "extraction drops" not in cc.WRITE_COMMANDS


def _checked(monkeypatch, llm):
    monkeypatch.setattr(runner, "default_llm", lambda model: llm)
    monkeypatch.setattr("artmind.cli._extraction_check_model", lambda: "m1")


def test_provider_error_text_stays_off_stdout(tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)

    def llm(prompt):
        raise RuntimeError("echo: Dana Ortiz restarted the batch")

    _checked(monkeypatch, llm)
    payload = _invoke(["check", "--domain", "ops"])
    assert "Dana" not in json.dumps(payload)
    assert "c1: writer: RuntimeError" in payload["warnings"]
    assert "error" not in payload["chunks"][0]
    assert "Dana Ortiz restarted" in json.loads(open(payload["run"]).read())["chunks"][0]["error"]


def _good_llm(prompt):
    if "never saw the passage" in prompt:
        return json.dumps({"claims": ["Dana Ortiz restarted a batch."]})
    return json.dumps({"claims": [{"claim": "c", "recovered": "yes"}]})


def test_compare_prints_the_difference(tmp_path, monkeypatch):
    logs = _vault(tmp_path, monkeypatch)
    _checked(monkeypatch, _good_llm)
    earlier = runner.write_run({"summary": {"claims": 0.25, "roles": None, "dates": None},
                                "chunks": []}, logs / "old")
    payload = _invoke(["check", "--domain", "ops", "--compare", str(earlier)])
    assert payload["compare"] == {"claims": 0.75, "roles": None, "dates": None}


def test_missing_compare_or_sample_from_path_exits_1(tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    _checked(monkeypatch, _good_llm)
    for flag in ("--compare", "--sampleFrom"):
        out = CliRunner().invoke(cli, ["extraction", "check", "--domain", "ops", flag, str(tmp_path / "nope.json")])
        assert out.exit_code == 1 and "cannot read run" in out.output


def test_a_passage_without_claims_is_not_a_warning(tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)

    def llm(prompt):
        return json.dumps({"claims": ["x"]}) if "never saw the passage" in prompt else json.dumps({"claims": []})

    _checked(monkeypatch, llm)
    payload = _invoke(["check", "--domain", "ops"])
    assert payload["summary"]["skipped"] == 1
    assert not any("c1" in w for w in payload["warnings"])
