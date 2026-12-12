"""Clause citations found and classified by code (P5b task 3). Synthetic text only."""
from artmind.parts import citations as c
from artmind.schema_validate import DEFAULT_CITATION_WORDS
from _parts import CHANGE_NOTE, MSA

WORDS = list(DEFAULT_CITATION_WORDS)


def _found(body):
    return c.find(body, WORDS)


def _one(body, word_number):
    return next(x for x in _found(body) if f"{x.word} {x.number}" == word_number)


def test_amending_citation_in_change_note():
    cit = _one(CHANGE_NOTE, "Clause 12.3")
    assert cit.reference == "MSA7"
    assert c.kind(CHANGE_NOTE, cit) == "AMENDS"
    assert CHANGE_NOTE[cit.start:cit.end] == "Clause 12.3"
    got = c.resolve(cit, own_identity="folder~abc", own_references={"CN12"}, own_numbers={"1", "1.1", "1.2"},
                    opening_references={"CN12", "MSA7"})
    assert got == "MSA7#12.3"


def test_internal_unqualified_citation_resolves_to_own_identity():
    cit = _one(CHANGE_NOTE, "Clause 1.1")
    assert cit.reference is None
    assert c.kind(CHANGE_NOTE, cit) == "REFERS_TO"
    got = c.resolve(cit, own_identity="folder~abc", own_references={"CN12"}, own_numbers={"1", "1.1", "1.2"},
                    opening_references={"CN12", "MSA7"})
    assert got == "folder~abc#1.1"


def test_msa_internal_citation():
    cit = _one(MSA, "Clause 12.3")
    assert c.kind(MSA, cit) == "REFERS_TO"
    got = c.resolve(cit, own_identity="MSA7", own_references={"MSA7"}, own_numbers={"1.1", "12.1", "12.3"},
                    opening_references={"MSA7"})
    assert got == "MSA7#12.3"


def test_schedule_is_refers_to_and_unresolved_without_target():
    cit = _one(MSA, "Schedule 2")
    assert c.kind(MSA, cit) == "REFERS_TO"
    assert c.resolve(cit, own_identity="MSA7", own_references={"MSA7"}, own_numbers={"1.1"},
                     opening_references={"MSA7"}) is None


def test_explicit_reference_that_is_own_resolves_to_own_identity():
    body = "See Clause 4 of the CN-12 for details."
    cit = _one(body, "Clause 4")
    assert cit.reference == "CN12"
    assert c.resolve(cit, own_identity="folder~abc", own_references={"CN12"}, own_numbers=set(),
                     opening_references={"CN12"}) == "folder~abc#4"


def test_of_this_agreement_is_own_document():
    body = "Subject to Clause 4 of this Agreement, the Supplier shall pay."
    cit = _one(body, "Clause 4")
    got = c.resolve(cit, own_identity="MSA7", own_references={"MSA7"}, own_numbers=set(),
                    opening_references={"MSA7", "ABC1"})
    assert got == "MSA7#4"


def test_of_the_agreement_is_the_single_other_document():
    body = "Clause 9 of the Agreement is amended."
    cit = _one(body, "Clause 9")
    assert cit.reference is None
    assert c.resolve(cit, own_identity="folder~abc", own_references={"CN12"}, own_numbers={"9"},
                     opening_references={"CN12", "MSA7"}) == "MSA7#9"


def test_of_the_agreement_with_no_other_or_two_others_is_unresolved():
    cit = _one("Clause 9 of the Agreement is amended.", "Clause 9")
    assert c.resolve(cit, own_identity="f", own_references={"CN12"}, own_numbers=set(),
                     opening_references={"CN12"}) is None
    assert c.resolve(cit, own_identity="f", own_references={"CN12"}, own_numbers=set(),
                     opening_references={"CN12", "MSA7", "SOW3"}) is None


def test_unqualified_not_own_and_two_other_references_is_unresolved():
    cit = _one("As set out in Clause 77.", "Clause 77")
    assert c.resolve(cit, own_identity="f", own_references={"CN12"}, own_numbers={"1"},
                     opening_references={"CN12", "MSA7", "SOW3"}) is None


def test_unqualified_not_own_single_other_reference():
    cit = _one("As set out in Clause 77.", "Clause 77")
    assert c.resolve(cit, own_identity="f", own_references={"CN12"}, own_numbers={"1"},
                     opening_references={"CN12", "MSA7"}) == "MSA7#77"


def test_plural_citations():
    cits = _found("Clauses 3 and 4 apply.")
    assert [(x.word, x.number) for x in cits] == [("Clause", "3"), ("Clause", "4")]
    cits = _found("See Clauses 3, 4 and 5.1 of the MSA-7.")
    assert [x.number for x in cits] == ["3", "4", "5.1"]
    assert all(x.reference == "MSA7" for x in cits)


def test_word_inside_another_word_does_not_match():
    assert _found("Subsection 4 and Reclause 5 are not citations.") == []
    assert c.find("Subsection 4 applies.", ["Section"]) == []


def test_case_insensitive_and_letter_numbers():
    cits = _found("see clause 2.1 and SCHEDULE A")
    assert [(x.word, x.number) for x in cits] == [("clause", "2.1"), ("SCHEDULE", "A")]


def test_trailing_full_stop_is_not_part_of_number():
    (cit,) = _found("as in Clause 1.1.")
    assert cit.number == "1.1"


def test_kind_is_decided_in_the_citing_sentence_only():
    body = "Clause 5 is described below. Clause 6 is amended."
    five, six = _found(body)
    assert c.kind(body, five) == "REFERS_TO"
    assert c.kind(body, six) == "AMENDS"


def test_kind_phrases_overridable():
    body = "Clause 5 is varied by the parties."
    (cit,) = _found(body)
    assert c.kind(body, cit) == "REFERS_TO"
    assert c.kind(body, cit, phrases=("is varied",)) == "AMENDS"
