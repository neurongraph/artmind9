from artmind.linking.candidates import CANDIDATE_CAP, build
from artmind.vocabulary.model import Entry, Vocabulary
from _linking import SCHEMA, vocabulary


def names(cands):
    return [c.name for c in cands]


def test_narrator_first_then_forms_found_in_the_chunk():
    cands, capped = build("Mara and Tobin Vale walked to Northwind Harbour.", vocabulary(), SCHEMA)
    assert names(cands)[0] == "Ash Ren"
    assert set(names(cands)) == {"Ash Ren", "Mara Quill", "Tobin Vale", "Northwind Harbour"}
    assert [c.number for c in cands] == [1, 2, 3, 4]
    assert capped is False


def test_rejected_and_absent_entries_are_left_out():
    cands, _ = build("Old Name stayed home.", vocabulary(), SCHEMA)
    assert names(cands) == ["Ash Ren"]


def test_initial_form_matches():
    cands, _ = build("Lunch with Tobin V today.", vocabulary(), SCHEMA)
    assert "Tobin Vale" in names(cands)


def test_whole_words_only():
    cands, _ = build("Marathon training.", vocabulary(), SCHEMA)
    assert "Mara Quill" not in names(cands)


def test_only_name_classes():
    vocab = Vocabulary("journal", [Entry("v-1", "Anxiety", "EMOTION", "accepted")])
    cands, _ = build("Anxiety again.", vocab, SCHEMA)
    assert cands == []


def test_cap_keeps_longest_matches_and_reports_it():
    entries = [Entry(f"v-{i:08d}", f"Person{i} Surname", "PERSON", "accepted") for i in range(70)]
    text = " ".join(f"Person{i} Surname." for i in range(70))
    cands, capped = build(text, Vocabulary("journal", entries), SCHEMA, cap=10)
    assert len(cands) == 10 and capped is True
    assert CANDIDATE_CAP == 60


def test_accepted_before_pending_at_equal_length():
    vocab = Vocabulary("journal", [
        Entry("v-a", "Kit Moor", "PERSON", "pending"),
        Entry("v-b", "Kit Moss", "PERSON", "accepted"),
    ])
    cands, _ = build("Kit Moor and Kit Moss.", vocab, SCHEMA, cap=1)
    assert names(cands) == ["Kit Moss"]
