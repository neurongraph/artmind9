from artmind.vocabulary import model, propose
from artmind.vocabulary.model import Entry, Vocabulary
from artmind.vocabulary.propose import Document

SCHEMA = {"entity_types": {"PERSON": {"identity": "name"},
                           "ORGANIZATION": {"identity": "name", "admit": "always"},
                           "EMOTION": {"identity": "category"}}}
DOCS = [
    Document("d1", "2024-01-02 notes", "Mara Quill met Tobin Vale. Mara said Mum was well."),
    Document("d2", "2024-01-09 notes", "Lunch with Mara Q and Tobin. Northwind Mills called."),
    Document("d3", "policy_aml", "Tobin Vale signed. Ines Ward visited once."),
]


def answer(*things):
    return {"things": [dict(zip(("name", "class", "forms"), t)) for t in things]}


def run(answers, vocab=None):
    cands, drops = [], {}
    for ans, docs in answers:
        c, d = propose.candidates_from_answer(ans, classes=["ORGANIZATION", "PERSON"], documents=docs,
                                              stems=[x.stem for x in DOCS])
        cands += c
        for k, n in d.items():
            drops[k] = drops.get(k, 0) + n
    groups = propose.group(cands, DOCS)
    return propose.admit(groups, DOCS, SCHEMA, vocab or Vocabulary("journal", [])), drops


def test_recurring_names_become_pending_and_single_ones_stay_out():
    res, _ = run([
        (answer(("Mara Quill", "PERSON", ["Mara", "Mum"]), ("Tobin Vale", "PERSON", ["Tobin"])), DOCS[:1]),
        (answer(("Mara Q", "PERSON", []), ("Tobin", "PERSON", []),
                ("Northwind Mills", "ORGANIZATION", [])), DOCS[1:2]),
        (answer(("Tobin Vale", "PERSON", []), ("Ines Ward", "PERSON", [])), DOCS[2:]),
    ])
    by_name = {e.name: e for e in res.vocabulary.entries}
    assert set(by_name) == {"Mara Quill", "Tobin Vale", "Northwind Mills"}
    mara = by_name["Mara Quill"]
    assert mara.status == "pending" and mara.documents == 2
    assert set(mara.aliases) == {"Mara", "Mara Q"} and mara.proposed_aliases == ["Mum"]   # kin -> proposed
    assert by_name["Tobin Vale"].documents == 3
    assert by_name["Northwind Mills"].documents == 1                                     # admit: always
    assert res.stats["added"] == 3 and res.stats["document_scoped"] == 1                 # Ines Ward


def test_span_check_filename_forms_and_undeclared_classes_are_dropped():
    c, drops = propose.candidates_from_answer(
        answer(("Zed Unknown", "PERSON", []), ("policy_aml", "ORGANIZATION", []), ("Mara Quill", "PLACE", []),
               ("she", "PERSON", [])),
        classes=["ORGANIZATION", "PERSON"], documents=DOCS, stems=[d.stem for d in DOCS])
    assert c == []
    assert drops == {"not_in_text": 1, "filename_form": 1, "undeclared_class": 1, "pronoun": 1}


def test_kin_words_never_join_two_names():
    docs = [Document("a", "a", "Dad and Rex Lane went out."), Document("b", "b", "Dad met Ola Finch. Rex Lane too.")]
    c1, _ = propose.candidates_from_answer(answer(("Rex Lane", "PERSON", ["Dad"])), classes=["PERSON"],
                                           documents=docs[:1], stems=[])
    c2, _ = propose.candidates_from_answer(answer(("Ola Finch", "PERSON", ["Dad"]), ("Rex Lane", "PERSON", [])),
                                           classes=["PERSON"], documents=docs[1:], stems=[])
    groups = propose.group(c1 + c2, docs)
    assert sorted(g.name for g in groups) == ["Ola Finch", "Rex Lane"]


def test_existing_entries_are_updated_not_duplicated_and_rejections_stick():
    vocab = Vocabulary("journal", [
        Entry(id="v-m", name="Mara Quill", entity_class="PERSON", status="accepted"),
        Entry(id="v-t", name="Tobin Vale", entity_class="PERSON", status="rejected"),
    ])
    res, _ = run([(answer(("Mara Quill", "PERSON", ["Mara"]), ("Tobin Vale", "PERSON", ["Tobin"])), DOCS[:1]),
                  (answer(("Mara Q", "PERSON", []), ("Tobin", "PERSON", [])), DOCS[1:2])], vocab)
    m = res.vocabulary.get("v-m")
    assert m.status == "accepted" and m.aliases == [] and set(m.proposed_aliases) == {"Mara", "Mara Q"}
    assert m.documents == 2
    assert res.vocabulary.get("v-t").status == "rejected"
    assert res.stats == {"added": 0, "updated": 1, "previously_rejected": 1, "document_scoped": 0}


def test_admission_is_deterministic():
    a, _ = run([(answer(("Tobin Vale", "PERSON", ["Tobin"])), DOCS[:1]), (answer(("Tobin", "PERSON", [])), DOCS[1:2])])
    b, _ = run([(answer(("Tobin Vale", "PERSON", ["Tobin"])), DOCS[:1]), (answer(("Tobin", "PERSON", [])), DOCS[1:2])])
    assert [e.to_yaml() for e in a.vocabulary.entries] == [e.to_yaml() for e in b.vocabulary.entries]


def test_a_name_equal_to_a_disambiguated_entry_is_a_match_and_the_file_stays_valid():
    vocab = Vocabulary("journal", [Entry(id="v-t", name="Tobin Vale", entity_class="PERSON",
                                         status="accepted", disambiguator="the elder")])
    res, _ = run([(answer(("Tobin Vale", "PERSON", [])), DOCS[:1]), (answer(("Tobin Vale", "PERSON", [])), DOCS[2:])],
                 vocab)
    assert [e.id for e in res.vocabulary.entries] == ["v-t"]
    assert res.vocabulary.get("v-t").documents == 2 and res.stats["added"] == 0
    model.check(res.vocabulary)


def test_admit_result_passes_check_and_does_not_change_the_input():
    vocab = Vocabulary("journal", [Entry(id="v-x", name="Ines Ward", entity_class="PERSON", status="pending")])
    res, _ = run([(answer(("Tobin Vale", "PERSON", ["Tobin"])), DOCS[:1]), (answer(("Tobin", "PERSON", [])), DOCS[1:2])],
                 vocab)
    model.check(res.vocabulary)
    assert [e.id for e in vocab.entries] == ["v-x"]
