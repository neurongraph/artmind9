"""A merged entry keeps counting documents over all its own forms; accept's line names added aliases."""
from artmind.vocabulary import propose, review
from artmind.vocabulary.model import Entry, Vocabulary
from artmind.vocabulary.propose import Document

SCHEMA = {"entity_types": {"PERSON": {"identity": "name"}}}
DOCS = [Document("d1", "n1", "Mara Quill met Tobin."),
        Document("d2", "n2", "M. Quill called."),
        Document("d3", "n3", "M. Quill wrote.")]


def test_a_merged_entry_counts_documents_over_every_own_form():
    e = Entry(id="v-a", name="Mara Quill", entity_class="PERSON", aliases=["M. Quill"], status="accepted",
              documents=3)
    ans = {"things": [{"name": "Mara Quill", "class": "PERSON", "forms": []}]}
    cands, _ = propose.candidates_from_answer(ans, classes=["PERSON"], documents=DOCS, stems=[])
    result = propose.admit(propose.group(cands, DOCS), DOCS, SCHEMA, Vocabulary("journal", [e]))
    assert result.vocabulary.get("v-a").documents == 3


def test_accept_line_names_the_aliases_it_adds():
    v = Vocabulary("journal", [Entry(id="v-a", name="Mara Quill", entity_class="PERSON", aliases=["Mara"])])
    _, line = review.accept(v, "v-a", aliases=["Mum", "Mara"])
    assert line == "v-a Mara Quill -> accepted (+ aliases: Mum)"
