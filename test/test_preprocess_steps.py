"""The names step, LLM steps and the runner (spec 2026-12-05 §5-§7). Invented names and text."""
import json
from contextlib import contextmanager

import pytest

import artmind.preprocess.llm_step as llm_step
from artmind.preprocess.llm_step import (
    PREPROCESS_WHOLE_MAX_CHARS,
    check_fidelity,
    join_paragraphs,
    run_llm_step,
    split_paragraphs,
)
from artmind.preprocess.model import StepSpec
from artmind.preprocess.names_step import run_names_step
from artmind.preprocess.run import run_recipe, summary
from artmind.preprocess.store import LoadedRecipe
from artmind.preprocess.model import parse_recipe

SCHEMA = {"name": "journal", "entity_types": {
    "PERSON": {"kind": "occurrent", "identity": "name"},
    "MEETING": {"kind": "occurrent", "identity": "occasion"},
}}

TRANSCRIPT = (
    "[00:00:01] Today Jonn and Marlo went to the market at 9.\n\n"
    "[00:01:10] Marlo bought 3 apples for Teodor.\n"
)


@pytest.fixture
def home(tmp_path, monkeypatch):
    import paths

    plan = tmp_path / "plan"
    plan.mkdir()
    monkeypatch.setattr(paths, "DOMAIN_PLAN_DIR", plan)
    monkeypatch.setattr(paths, "LOGS_DIR", tmp_path / "logs")
    return tmp_path


class _Session:
    def __init__(self, rows, calls):
        self.rows, self.calls = rows, calls

    def run(self, cypher, **params):
        self.calls.append((cypher, params))
        rows = self.rows

        class R:
            def data(self_inner):
                return rows

        return R()


def _factory(rows, calls=None):
    calls = [] if calls is None else calls

    @contextmanager
    def f():
        yield _Session(rows, calls)

    return f


def _broken_factory():
    @contextmanager
    def f():
        raise ConnectionError("graph down")
        yield  # pragma: no cover

    return f


ROWS = [
    {"name": "John", "entity_class": "PERSON", "aliases": [], "observations": 5},
    {"name": "Theodore", "entity_class": "PERSON", "aliases": ["Theo"], "observations": 3},
]
NAMES = StepSpec(id="names", kind="names")


# ── names step ──────────────────────────────────────────────────────────────


def test_names_step_applies_corrections_and_proposes(home):
    (home / "plan" / "journal.yaml").write_text("name_corrections: {PERSON: {Marlo: Marlowe}}\n")
    calls = []
    text, rec, det = run_names_step(TRANSCRIPT, domain="journal", schema=SCHEMA, step=NAMES,
                                    session_factory=_factory(ROWS, calls))
    assert "Marlowe went" in text and "Marlowe bought" in text and "Marlo " not in text
    assert rec == {"id": "names", "corrections": 2, "proposals": 2, "skipped": None}
    heard = {p["heard"]: p["candidates"][0]["name"] for p in det["proposals"]}
    assert heard == {"Jonn": "John", "Teodor": "Theodore"}
    assert "Jonn" in text and "Teodor" in text  # proposals never rewrite
    cypher, params = calls[0]
    assert params["classes"] == ["PERSON"] and params["domain"] == "journal"
    assert "MEETING" not in params["classes"]


def test_names_step_without_graph_still_corrects(home):
    (home / "plan" / "journal.yaml").write_text("name_corrections: {PERSON: {Marlo: Marlowe}}\n")
    text, rec, det = run_names_step(TRANSCRIPT, domain="journal", schema=SCHEMA, step=NAMES,
                                    session_factory=_broken_factory())
    assert "Marlowe" in text
    assert rec["corrections"] == 2 and rec["proposals"] == 0 and "graph unreachable" in rec["skipped"]
    assert det["proposals"] == []


def test_listed_names_and_narrator_count_in_an_empty_graph(home):
    (home / "plan" / "journal.yaml").write_text("narrator: {entity_class: PERSON, name: Theodore}\n")
    step = StepSpec(id="names", kind="names", names=("John",))
    _, rec, det = run_names_step(TRANSCRIPT, domain="journal", schema=SCHEMA, step=step,
                                 session_factory=_factory([]))
    got = {p["heard"]: p["candidates"][0] for p in det["proposals"]}
    assert got["Jonn"] == {"name": "John", "class": None, "score": 0.75}
    assert got["Teodor"]["name"] == "Theodore" and got["Teodor"]["class"] == "PERSON"


def test_rejected_spelling_is_not_proposed(home):
    (home / "plan" / "journal.yaml").write_text("name_rejections: [Jonn]\n")
    _, _, det = run_names_step(TRANSCRIPT, domain="journal", schema=SCHEMA, step=NAMES,
                               session_factory=_factory(ROWS))
    assert "Jonn" not in {p["heard"] for p in det["proposals"]}


def test_corrected_name_is_not_proposed_again(home):
    (home / "plan" / "journal.yaml").write_text("name_corrections: {PERSON: {Jonn: John}}\n")
    text, _, det = run_names_step(TRANSCRIPT, domain="journal", schema=SCHEMA, step=NAMES,
                                  session_factory=_factory([]))
    assert "John and" in text
    assert det["proposals"] == []


# ── paragraphs ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("text", [TRANSCRIPT, "\n\nA.\n\n\n  B.\n\n", "one", "", "A.\n \nB."])
def test_split_join_round_trip(text):
    assert join_paragraphs(*split_paragraphs(text)) == text


def test_stamps_are_held_out():
    _, paras = split_paragraphs(TRANSCRIPT)
    assert [p.stamp for p in paras] == ["[00:00:01] ", "[00:01:10] "]
    assert paras[1].body == "Marlo bought 3 apples for Teodor."


# ── fidelity ────────────────────────────────────────────────────────────────


def test_fidelity_checks():
    assert check_fidelity("at 9 and 10", "at 9", {"keep_numbers": True}) == "numbers lost: 1"
    assert check_fidelity("Marlo ran", "he ran", {"keep_capitalised": True}) == "capitalised words lost: 1"
    assert check_fidelity("Marlo ran", "he ran", {"keep_capitalised": True}, {"Marlo"}) is None
    assert check_fidelity("x" * 100, "x" * 70, {"max_shrink": 0.25}) == "shrank by more than 25%"
    assert check_fidelity("x" * 100, "x" * 80, {"max_shrink": 0.25}) is None
    assert check_fidelity("text", "  ", {}) == "empty answer"


# ── llm step ────────────────────────────────────────────────────────────────

CLEAN = StepSpec(id="clean", kind="llm", mode="per_paragraph", prompt="clean.md",
                 check={"keep_numbers": True})
WHOLE = StepSpec(id="structure", kind="llm", mode="whole", prompt="s.md", check={})


@pytest.fixture
def llm(monkeypatch):
    prompts = []

    def fake(model, prompt):
        prompts.append(prompt)
        body = prompt.split("TEXT:\n", 1)[1]
        if "drop me" in body:
            return ""
        return body.replace("went", "walked")

    monkeypatch.setattr(llm_step, "_preprocess_llm", fake)
    return prompts


def _run(text, step=CLEAN, template="Clean it.\nTEXT:\n{text}", **kw):
    return run_llm_step(text, step, template, recipe="voice-note", version=1, model="m", **kw)


def test_per_paragraph_one_call_each_stamp_restored(home, llm):
    out, rec = _run(TRANSCRIPT)
    assert len(llm) == 2
    assert all("[00:" not in p for p in llm)
    assert "Marlo bought" not in llm[0] and "Jonn" not in llm[1]
    assert out == TRANSCRIPT.replace("went", "walked")
    assert rec == {"id": "clean", "calls": 2, "cached": 0, "fell_back": False}


def test_a_dropped_paragraph_falls_back_alone(home, llm):
    text = "[00:00:01] drop me please.\n\n[00:00:09] Jonn went home.\n"
    out, rec = _run(text)
    assert out == "[00:00:01] drop me please.\n\n[00:00:09] Jonn walked home.\n"
    assert rec["fell_back"] is False and rec["fell_back_paragraphs"] == 1 and rec["reason"] == "empty answer"


def test_number_loss_falls_back(home, monkeypatch):
    monkeypatch.setattr(llm_step, "_preprocess_llm", lambda m, p: "They went to the market.")
    out, rec = _run("[00:00:01] They went at 9.\n")
    assert out == "[00:00:01] They went at 9.\n"
    assert rec["fell_back"] is True and rec["reason"] == "numbers lost: 1"


def test_second_run_is_all_cache_hits(home, llm):
    _run(TRANSCRIPT)
    out, rec = _run(TRANSCRIPT)
    assert len(llm) == 2  # no new call
    assert rec["calls"] == 0 and rec["cached"] == 2
    assert out == TRANSCRIPT.replace("went", "walked")


def test_cache_misses_on_prompt_model_or_proposals(home, llm):
    _run(TRANSCRIPT)
    _run(TRANSCRIPT, template="Clean it well.\nTEXT:\n{text}")
    assert len(llm) == 4
    run_llm_step(TRANSCRIPT, CLEAN, "Clean it.\nTEXT:\n{text}", recipe="voice-note", version=1, model="other")
    assert len(llm) == 6
    _run(TRANSCRIPT, template="{proposals}\nTEXT:\n{text}",
         proposals=[{"heard": "Jonn", "candidates": [{"name": "John"}]}])
    assert "- Jonn: possibly John" in llm[-1]


def test_whole_mode_refuses_long_text_without_a_call(home, llm):
    text = "word " * (PREPROCESS_WHOLE_MAX_CHARS // 4)
    out, rec = _run(text, step=WHOLE)
    assert out == text and llm == []
    assert rec["fell_back"] is True and "too long" in rec["reason"]


def test_whole_mode_one_call(home, llm):
    out, rec = _run(TRANSCRIPT, step=WHOLE)
    assert len(llm) == 1 and out == TRANSCRIPT.replace("went", "walked")


def test_provider_failure_keeps_text(home):
    # the conftest seam answers None, as a failed provider does
    out, rec = _run(TRANSCRIPT)
    assert out == TRANSCRIPT and rec["fell_back"] is True and rec["reason"] == "no answer"


# ── runner ──────────────────────────────────────────────────────────────────

RECIPE = {
    "name": "voice-note", "version": 1, "applies_to": ["audio"],
    "steps": [{"id": "names", "kind": "names"},
              {"id": "clean", "kind": "llm", "mode": "per_paragraph", "prompt": "clean.md",
               "check": {"keep_capitalised": True}}],
}


def _recipe(prompt="Clean.\nTEXT:\n{text}"):
    return LoadedRecipe(spec=parse_recipe(RECIPE, "voice-note"), prompts={"clean.md": prompt}, path=None)


def test_runner_order_record_and_no_text_in_record(home, llm):
    (home / "plan" / "journal.yaml").write_text("name_corrections: {PERSON: {Marlo: Marlowe}}\n")
    res = run_recipe(TRANSCRIPT, _recipe(), domain="journal", schema=SCHEMA, model="m",
                     session_factory=_factory(ROWS))
    assert "Jonn and Marlowe walked" in res.body
    assert [s["id"] for s in res.record["steps"]] == ["names", "clean"]
    assert res.record["model"] == "m" and res.record["recipe"] == "voice-note"
    blob = json.dumps(res.record)
    for word in ("Jonn", "Marlo", "market", "apples"):
        assert word not in blob
    assert res.details["corrections"][0]["step"] == "names"
    assert summary(res.record) == {"recipe": "voice-note", "steps": 2, "corrections": 2,
                                   "proposals": 2, "fell_back": []}


def test_a_step_that_raises_keeps_its_input(home, llm):
    (home / "plan" / "journal.yaml").write_text("name_corrections: [broken]\n")
    res = run_recipe(TRANSCRIPT, _recipe(), domain="journal", schema=SCHEMA, model="m",
                     session_factory=_factory(ROWS))
    first = res.record["steps"][0]
    assert first["fell_back"] is True and "DomainConfigError" in first["reason"]
    assert res.body == TRANSCRIPT.replace("went", "walked")


def test_model_comes_from_config_env(home, monkeypatch):
    import utils.functions as uf

    monkeypatch.setattr(uf, "load_env", lambda: {"ARTMIND_KG_LLM_MODEL": "configured-model"})
    res = run_recipe(TRANSCRIPT, _recipe(), domain="journal", schema=SCHEMA, session_factory=_factory([]))
    assert res.record["model"] == "configured-model"


# ── fidelity on summaries (stamps, fillers, repeats, possessives) ─────────────

RAW_TALK = (
    "[00:00:01] So today Jonn and I went to the market at 9.\n\n"
    "[00:01:10] **SPEAKER_00:** Um, Marlowe's sister bought 3 apples. Yeah. Then 3 more.\n"
)
BOTH = {"keep_numbers": True, "keep_capitalised": True}


def test_a_faithful_summary_passes():
    summary = "- I went to the market with Jonn at 9.\n- Marlowe sister bought 3 apples, then more.\n"
    assert check_fidelity(RAW_TALK, summary, BOTH) is None


def test_a_summary_that_drops_a_name_fails():
    summary = "- I went to the market at 9.\n- Marlowe's sister bought 3 apples.\n"
    assert check_fidelity(RAW_TALK, summary, BOTH) == "capitalised words lost: 1"


def test_a_summary_that_drops_a_number_fails():
    summary = "- I went to the market with Jonn.\n- Marlowe's sister bought 3 apples.\n"
    assert check_fidelity(RAW_TALK, summary, BOTH) == "numbers lost: 1"


def test_stamps_and_speaker_labels_are_not_numbers():
    assert check_fidelity("[01:02:03] **SPEAKER_01:** Hello.", "Hello.", {"keep_numbers": True}) is None


def test_a_name_at_a_sentence_start_still_counts():
    assert check_fidelity("Teodor called. It rained.", "It rained.", {"keep_capitalised": True}) \
        == "capitalised words lost: 1"


# ── fidelity tolerates corrections, connectives and spoken times ─────────────

def test_a_name_respelled_closely_is_kept():
    # The step fixed a mishearing the names step did not know: not a loss.
    assert check_fidelity("Teodorra met Kestral.", "Teodora met Kestrel.", {"keep_capitalised": True}) is None


def test_a_name_replaced_by_a_different_name_is_lost():
    assert check_fidelity("Teodora met Brixton.", "Teodora met Quillan.", {"keep_capitalised": True}) \
        == "capitalised words lost: 1"


def test_a_short_name_must_match_exactly():
    assert check_fidelity("Jonn left.", "Jann left.", {"keep_capitalised": True}) == "capitalised words lost: 1"


def test_a_close_spelling_must_be_capitalised_in_the_answer():
    assert check_fidelity("Teodorra left.", "then Teodora left.", {"keep_capitalised": True}) is None
    assert check_fidelity("Teodorra left.", "then teodora left.", {"keep_capitalised": True}) \
        == "capitalised words lost: 1"


def test_sentence_opening_connectives_are_not_names():
    raw = "It rained. Meanwhile the shop shut. Thankfully I'd left. Essentially done. I've gone."
    assert check_fidelity(raw, "It rained and the shop shut after I left.", {"keep_capitalised": True}) is None


def test_a_capitalised_word_also_written_lowercase_is_not_a_name():
    raw = "Little was said. We had a little rain."
    assert check_fidelity(raw, "Not much was said; it rained.", {"keep_capitalised": True}) is None


def test_a_spoken_time_matches_its_written_form():
    raw = "The flight at 5 30, sorry, 6.30. Back by 3 30."
    assert check_fidelity(raw, "The 6:30 flight (I first said 5.30). Back by 3.30.", {"keep_numbers": True}) is None


def test_a_spoken_time_still_has_to_appear():
    assert check_fidelity("At 5 30 and then 7.", "At 5.30.", {"keep_numbers": True}) == "numbers lost: 1"


def test_spoken_openers_are_not_names():
    raw = "Looks like rain. Little did I know."
    assert check_fidelity(raw, "Rain was coming; I had no idea.", {"keep_capitalised": True}) is None
