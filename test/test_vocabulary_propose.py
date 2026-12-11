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
    res, _ = run([(answer(("Mara Quill", "PERSON", ["Mara"]), ("Tobin Vale", "PERSON", [])), DOCS[:1]),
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


def _groups(things_by_doc, docs):
    cands = []
    for things, window in things_by_doc:
        c, _ = propose.candidates_from_answer(answer(*things), classes=["PERSON"], documents=window, stems=[])
        cands += c
    return propose.group(cands, docs)


def test_a_shared_surname_or_first_name_does_not_chain_two_people():
    docs = [Document("a", "a", "Mara Quill and Jon Quill came. Mara Lee too."),
            Document("b", "b", "Quill spoke. Mara Lee left. Jon Quill and Mara Quill sat.")]
    groups = _groups([([("Mara Quill", "PERSON", ["Quill"]), ("Jon Quill", "PERSON", ["Quill"]),
                        ("Mara Lee", "PERSON", ["Mara"])], docs)], docs)
    assert sorted(g.name for g in groups) == ["Jon Quill", "Mara Lee", "Mara Quill"]


def test_a_bare_name_joins_its_only_owner_and_ambiguous_bare_names_stay_apart():
    docs = [Document("a", "a", "Mara Quill and Mara Lee and Tobin Vale. Tobin and Mara spoke."),
            Document("b", "b", "Tobin Vale. Mara. Tobin.")]
    groups = _groups([([("Mara Quill", "PERSON", []), ("Mara Lee", "PERSON", []), ("Tobin Vale", "PERSON", [])],
                       docs[:1]),
                      ([("Mara", "PERSON", []), ("Tobin", "PERSON", [])], docs[1:])], docs)
    by = {g.name: g for g in groups}
    assert sorted(by) == ["Mara", "Mara Lee", "Mara Quill", "Tobin Vale"]
    assert set(by["Tobin Vale"].forms) == {"tobin vale", "tobin"}


def test_bare_names_from_several_windows_with_no_owner_form_one_group():
    docs = [Document("a", "a", "Tobin came."), Document("b", "b", "Tobin left.")]
    groups = _groups([([("Tobin", "PERSON", [])], docs[:1]), ([("Tobin", "PERSON", [])], docs[1:])], docs)
    assert [g.name for g in groups] == ["Tobin"]


def test_a_common_word_form_counts_only_where_written_as_given():
    docs = [Document("a", "a", "Will Rees came. He will go."), Document("b", "b", "We will see. Will Rees left."),
            Document("c", "c", "Nothing will happen.")]
    res = propose.admit(_groups([([("Will Rees", "PERSON", ["Will"])], docs)], docs), docs, SCHEMA,
                        Vocabulary("journal", []))
    assert res.vocabulary.entries[0].documents == 2
    docs2 = [Document("a", "a", "Will Rees came. He will go."), Document("c", "c", "Nothing will happen.")]
    res = propose.admit(_groups([([("Will Rees", "PERSON", ["Will"])], docs2)], docs2), docs2, SCHEMA,
                        Vocabulary("journal", []))
    assert res.stats["document_scoped"] == 1


def test_documents_are_normalised_once(monkeypatch):
    calls = []
    real = propose.normalise
    monkeypatch.setattr(propose, "normalise", lambda t: calls.append(1) or real(t))
    docs = [Document(str(i), "s", f"Tobin Vale {i}") for i in range(5)]
    before = len(calls)
    for _ in range(3):
        [d.normalised for d in docs]
    assert len(calls) - before <= 5


def test_a_group_matching_two_entries_prefers_equal_name_and_adds_no_owned_form():
    vocab = Vocabulary("journal", [
        Entry(id="v-a", name="Tobin", entity_class="PERSON", status="pending", aliases=["Tobin Vale"]),
        Entry(id="v-z", name="Tobin Vale", entity_class="PERSON", status="pending"),
        Entry(id="v-b", name="Tobe", entity_class="PERSON", status="accepted", proposed_aliases=["Tobi"]),
    ])
    docs = [Document("t", "t", "Tobi Tobin Vale")]
    c, _ = propose.candidates_from_answer(answer(("Tobin Vale", "PERSON", ["Tobin", "Tobi", "Toby"])),
                                          classes=["PERSON"], documents=docs + [Document("u", "u", "Toby")], stems=[])
    res = propose.admit(propose.group(c, docs), docs, SCHEMA, vocab)
    z = res.vocabulary.get("v-z")
    assert z.documents == 1
    assert "Tobin" not in z.aliases and "Tobi" not in z.aliases and "Tobin Vale" not in z.aliases
    assert [e.id for e in res.vocabulary.entries] == ["v-a", "v-z", "v-b"]
    model.check(res.vocabulary)


def test_a_group_prefers_an_accepted_entry_over_a_pending_one_when_no_name_is_equal():
    vocab = Vocabulary("journal", [
        Entry(id="v-1", name="Tobin V", entity_class="PERSON", status="pending", aliases=["Tobin"]),
        Entry(id="v-2", name="Toby Vale", entity_class="PERSON", status="accepted", aliases=["Tobin"]),
    ])
    docs = [Document("a", "a", "Tobin came."), Document("b", "b", "Tobin left.")]
    c, _ = propose.candidates_from_answer(answer(("Tobin", "PERSON", [])), classes=["PERSON"], documents=docs,
                                          stems=[])
    res = propose.admit(propose.group(c, docs), docs, SCHEMA, vocab)
    assert res.vocabulary.get("v-2").documents == 2 and res.vocabulary.get("v-1").documents == 0


def test_a_group_matches_an_accepted_entrys_proposed_alias():
    vocab = Vocabulary("journal", [Entry(id="v-m", name="Mara Quill", entity_class="PERSON", status="accepted",
                                         proposed_aliases=["Mara"])])
    docs = [Document("a", "a", "Mara came."), Document("b", "b", "Mara left.")]
    c, _ = propose.candidates_from_answer(answer(("Mara", "PERSON", [])), classes=["PERSON"], documents=docs,
                                          stems=[])
    res = propose.admit(propose.group(c, docs), docs, SCHEMA, vocab)
    assert [e.id for e in res.vocabulary.entries] == ["v-m"] and res.stats["updated"] == 1


def test_a_form_listed_by_two_groups_neither_matches_nor_joins_an_entry():
    docs = [Document("a", "a", "Mara Quill and Mara Lee."), Document("b", "b", "Mara Quill met Mara Lee.")]
    groups = _groups([([("Mara Quill", "PERSON", ["Mara"]), ("Mara Lee", "PERSON", ["Mara"])], docs)], docs)
    res = propose.admit(groups, docs, SCHEMA, Vocabulary("journal", []))
    by = {e.name: e for e in res.vocabulary.entries}
    assert set(by) == {"Mara Quill", "Mara Lee"} and res.stats["added"] == 2
    assert all(e.aliases == [] for e in by.values())


def test_a_one_word_form_counts_by_capitalised_occurrence_in_any_case():
    docs = [Document("a", "a", "MARA came."), Document("b", "b", "Mara left."), Document("c", "c", "mara slept."),
            Document("d", "d", "Mara's hat.")]
    groups = _groups([([("MARA", "PERSON", [])], docs[:1]), ([("Mara", "PERSON", [])], docs[1:2])], docs)
    assert [g.forms for g in groups] == [{"mara": "Mara"}]          # tie -> title case
    res = propose.admit(groups, docs, SCHEMA, Vocabulary("journal", []))
    assert res.vocabulary.entries[0].documents == 3


def test_a_group_with_a_full_name_is_named_by_it_even_when_bare_names_are_more_frequent():
    docs = [Document("a", "a", "Mara Quill came. Mara left."), Document("b", "b", "Mara slept.")]
    groups = _groups([([("Mara", "PERSON", [])] * 5 + [("Mara Quill", "PERSON", [])], docs)], docs)
    assert [g.name for g in groups] == ["Mara Quill"]


def test_bare_names_sharing_an_ambiguous_word_form_one_group_and_one_entry():
    docs = [Document("a", "a", "Mara Quill and Mara Lee. Mara spoke."), Document("b", "b", "Mara Quill. Mara Lee."),
            Document("c", "c", "Mara left.")]
    groups = _groups([([("Mara Quill", "PERSON", []), ("Mara Lee", "PERSON", [])], docs[:2]),
                      ([("Mara", "PERSON", [])], docs[2:]), ([("Mara", "PERSON", [])], docs[:1])], docs)
    assert sorted(g.name for g in groups) == ["Mara", "Mara Lee", "Mara Quill"]
    res = propose.admit(groups, docs, SCHEMA, Vocabulary("journal", []))
    assert res.stats["added"] == 3 and res.stats["updated"] == 0


def test_a_prefixed_kin_word_is_kin_and_never_joins_two_names():
    docs = [Document("a", "a", "My dad and Rex Lane went out."), Document("b", "b", "My dad met Ola Finch.")]
    c1, _ = propose.candidates_from_answer(answer(("Rex Lane", "PERSON", ["my dad"])), classes=["PERSON"],
                                           documents=docs[:1], stems=[])
    c2, _ = propose.candidates_from_answer(answer(("Ola Finch", "PERSON", ["my dad"])), classes=["PERSON"],
                                           documents=docs[1:], stems=[])
    assert c1[0].kin_forms == ["my dad"]
    assert sorted(g.name for g in propose.group(c1 + c2, docs)) == ["Ola Finch", "Rex Lane"]


def test_malformed_answers_are_counted():
    docs = [Document("a", "a", "Mara Quill came. Mum too.")]
    kw = dict(classes=["PERSON"], documents=docs, stems=[])
    c, d = propose.candidates_from_answer(answer(("Mara Quill", "PERSON", "Mara")), **kw)
    assert [x.forms for x in c] == [["Mara Quill"]] and d == {"malformed": 1}
    c, d = propose.candidates_from_answer({"things": "Mara Quill"}, **kw)
    assert c == [] and d == {"malformed": 1}
    c, d = propose.candidates_from_answer(answer(("  ", "PERSON", [])), **kw)
    assert c == [] and d == {"malformed": 1}
    c, d = propose.candidates_from_answer(answer(("Mum", "PERSON", [])), **kw)
    assert c == [] and d == {"kin_only": 1}


def test_name_and_spelling_do_not_depend_on_order():
    import random

    docs = [Document("a", "a", "tobin vale and Tobin Vale and TOBIN VALE.")]
    cands = []
    for raw in ["Tobin Vale", "tobin vale", "Tobin Vale", "TOBIN VALE", "tobin vale"]:
        c, _ = propose.candidates_from_answer(answer((raw, "PERSON", [])), classes=["PERSON"], documents=docs,
                                              stems=[])
        cands += c
    outs = set()
    for seed in range(6):
        shuffled = cands[:]
        random.Random(seed).shuffle(shuffled)
        outs.add(repr([(g.name, sorted(g.forms.items())) for g in propose.group(shuffled, docs)]))
    assert len(outs) == 1
    assert propose.group(cands, docs)[0].name == "Tobin Vale"
