"""Name correction (spec 2026-12-05 §5). Invented names only."""
from artmind.name_correction import (
    KnownName,
    apply_corrections,
    candidate_phrases,
    propose,
    skeleton,
)

MARLO = {"marlo": ("Marlowe", "PERSON")}


def test_whole_word_only():
    text, recs = apply_corrections("Marlo came. Marlowe stayed. Marlotte left.", MARLO)
    assert text == "Marlowe came. Marlowe stayed. Marlotte left."
    assert [r["from"] for r in recs] == ["Marlo"]


def test_case_follows_first_letter():
    text, _ = apply_corrections("marlo and MARLO", MARLO)
    assert text == "marlowe and Marlowe"


def test_possessives_keep_their_ending():
    text, _ = apply_corrections("Marlo's bag and Marlo’s hat", MARLO)
    assert text == "Marlowe's bag and Marlowe’s hat"


def test_multi_word_spelling_across_a_line_break():
    text, recs = apply_corrections("met Anne\nMary today", {"anne mary": ("Annemarie", "PERSON")})
    assert text == "met Annemarie today"
    assert recs[0]["at"] == 4


def test_corrections_never_chain():
    corr = {"jonn": ("John", "PERSON"), "john": ("Jon", "PERSON")}
    text, recs = apply_corrections("Jonn", corr)
    assert text == "John"
    assert len(recs) == 1


def test_offsets_point_into_the_input():
    src = "Hello there, Marlo. Bye Marlo"
    _, recs = apply_corrections(src, MARLO)
    assert [src[r["at"]:r["at"] + 5] for r in recs] == ["Marlo", "Marlo"]
    assert recs[0] == {"from": "Marlo", "to": "Marlowe", "class": "PERSON", "at": 13}


def test_no_corrections_leaves_text_identical():
    src = "Marlow called about Marlowe."
    assert apply_corrections(src, {}) == (src, [])


def test_skeleton():
    assert skeleton("Teodor") == skeleton("Theodore")
    assert skeleton("Jonn") == skeleton("John")
    assert skeleton("Fillip") == skeleton("Philip")
    assert skeleton("Marla") != skeleton("Marlowe")


def test_candidate_phrases_drop_common_and_known_words():
    phrases = candidate_phrases("Then Jonn went out. Today Marlowe called.", known={"marlowe"})
    assert "jonn" in phrases
    assert "then" not in phrases and "today" not in phrases and "marlowe" not in phrases


def test_candidate_phrases_offsets_and_possessive():
    src = "We saw Jonn's car, then Jonn."
    phrases = candidate_phrases(src)
    assert phrases["jonn"].at == [7, 24]


def test_candidate_phrases_do_not_cross_punctuation():
    phrases = candidate_phrases("Marlo, Teodor went.")
    assert "marlo teodor" not in phrases
    assert {"marlo", "teodor"} <= set(phrases)


KNOWN = [
    KnownName("John", "PERSON", (), 5),
    KnownName("Theodore", "PERSON", ("Theo",), 4),
    KnownName("Philip", "PERSON", (), 3),
    KnownName("Marlowe", "PERSON", (), 9),
    KnownName("Ann Marie", "PERSON", (), 2),
    KnownName("Quill", "PERSON", (), 1),
]


def _proposed(text, known=KNOWN, rejected=frozenset()):
    return {p["heard"]: p for p in propose(candidate_phrases(text), known, rejected)}


def test_skeleton_lets_a_lower_ratio_qualify():
    got = _proposed("Jonn and Fillip came.")
    assert got["Jonn"]["candidates"][0]["name"] == "John"
    assert got["Fillip"]["candidates"][0]["name"] == "Philip"


def test_ratio_alone_qualifies():
    assert _proposed("Teodor came.")["Teodor"]["candidates"][0]["name"] == "Theodore"


def test_below_threshold_is_not_proposed():
    assert "Marla" not in _proposed("Marla came.")


def test_entity_with_too_few_observations_is_not_proposed():
    assert "Quil" not in _proposed("Quil came.")


def test_no_space_multi_word_name():
    assert _proposed("Annmarie came.")["Annmarie"]["candidates"][0]["name"] == "Ann Marie"


def test_rejected_spelling_is_not_proposed():
    assert "Jonn" not in _proposed("Jonn came.", rejected={"jonn"})


def test_empty_graph_proposes_nothing():
    assert propose(candidate_phrases("Jonn came."), []) == []


def test_namesake_is_a_proposal_never_a_rewrite():
    # Marlow is a different person; spelling cannot tell, so it is only proposed.
    src = "Marlow phoned this morning."
    got = _proposed(src)
    assert got["Marlow"]["candidates"][0]["name"] == "Marlowe"
    assert apply_corrections(src, {}) == (src, [])


def test_near_namesakes_both_offered_best_first():
    known = [KnownName("Priya", "PERSON", (), 3), KnownName("Pria", "PERSON", (), 3)]
    cands = _proposed("Priyah waved.", known)["Priyah"]["candidates"]
    assert [c["name"] for c in cands] == ["Priya", "Pria"]


def test_at_most_three_candidates():
    known = [KnownName(n, "PERSON", (), 3) for n in ("Dorran", "Dorrin", "Dorren", "Dorrun")]
    assert len(_proposed("Dorrn left.", known)["Dorrn"]["candidates"]) == 3
