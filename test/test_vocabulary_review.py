import pytest

from artmind.vocabulary import review
from artmind.vocabulary.model import Entry, Vocabulary, VocabularyError


def voc():
    return Vocabulary("journal", [
        Entry(id="v-a", name="Mara Quill", entity_class="PERSON", aliases=["Mara"], proposed_aliases=["Mum"],
              documents=4),
        Entry(id="v-b", name="M. Quill", entity_class="PERSON", aliases=["Quill"], documents=2, status="accepted"),
        Entry(id="v-c", name="Northwind Mills", entity_class="ORGANIZATION", documents=3),
    ])


def test_accept_moves_named_proposed_aliases_and_sets_the_narrator():
    v, line = review.accept(voc(), "v-a", aliases=["Mum", "MQ"], narrator=True)
    e = v.get("v-a")
    assert e.status == "accepted" and e.aliases == ["Mara", "Mum", "MQ"] and e.proposed_aliases == []
    assert e.narrator and "accepted" in line


def test_narrator_moves_from_one_entry_to_another():
    v, _ = review.accept(voc(), "v-a", narrator=True)
    v, _ = review.accept(v, "v-b", narrator=True)
    assert not v.get("v-a").narrator and v.get("v-b").narrator


def test_reject_refuses_the_narrator():
    v, _ = review.accept(voc(), "v-a", narrator=True)
    with pytest.raises(VocabularyError, match="narrator"):
        review.reject(v, "v-a")
    v, line = review.reject(voc(), "v-c")
    assert v.get("v-c").status == "rejected" and "rejected" in line


def test_rename_keeps_the_old_name_as_an_alias():
    v, _ = review.rename(voc(), "v-c", "Northwind Mills Ltd")
    e = v.get("v-c")
    assert e.name == "Northwind Mills Ltd" and e.aliases == ["Northwind Mills"]
    with pytest.raises(VocabularyError, match="empty"):
        review.rename(voc(), "v-c", "  ")


def test_rename_to_a_name_another_entry_of_the_class_has_is_refused():
    with pytest.raises(VocabularyError, match="same name"):
        review.rename(voc(), "v-b", "Mara Quill")


def test_merge_folds_the_dropped_entry_into_the_kept_one():
    v, line = review.merge(voc(), "v-a", "v-b")
    assert [e.id for e in v.entries] == ["v-a", "v-c"]
    e = v.get("v-a")
    assert e.aliases == ["Mara", "M. Quill", "Quill"] and e.merged_ids == ["v-b"]
    assert e.status == "accepted" and e.documents == 4      # an accepted side wins; the larger count
    assert "merged" in line


def test_merge_refuses_two_classes_and_itself():
    with pytest.raises(VocabularyError, match="class"):
        review.merge(voc(), "v-a", "v-c")
    with pytest.raises(VocabularyError, match="itself"):
        review.merge(voc(), "v-a", "v-a")


def test_split_moves_one_alias_to_a_new_pending_entry():
    v, line = review.split(voc(), "v-b", "Quill", name="Ada Quill", disambiguator="aunt")
    old, new = v.get("v-b"), v.entries[-1]
    assert old.aliases == []
    assert (new.name, new.entity_class, new.status, new.source, new.split_from, new.aliases, new.disambiguator) == \
        ("Ada Quill", "PERSON", "pending", "user", "v-b", ["Quill"], "aunt")
    with pytest.raises(VocabularyError, match="not an alias"):
        review.split(voc(), "v-b", "Nobody")


def test_split_to_a_name_an_existing_entry_has_is_refused():
    with pytest.raises(VocabularyError, match="same name"):
        review.split(voc(), "v-b", "Quill", name="Mara Quill")


def test_split_after_merge_does_not_reuse_the_dropped_id():
    base = Vocabulary("journal", [])
    ida = base.new_id("PERSON", "Mara Quill")
    idb = base.new_id("PERSON", "M. Quill")
    base.entries = [Entry(id=ida, name="Mara Quill", entity_class="PERSON", aliases=["Mara"]),
                    Entry(id=idb, name="M. Quill", entity_class="PERSON")]
    v, _ = review.merge(base, ida, idb)
    v2, _ = review.split(v, ida, "M. Quill", name="M. Quill")
    assert v2.entries[-1].id not in {ida, idb}


def test_split_records_the_exact_alias_form_moved():
    v, _ = review.split(voc(), "v-b", "quill", name="Ada Quill")
    assert v.entries[-1].split_alias == "Quill"


def test_merge_refuses_exactly_one_rejected_side():
    v, _ = review.reject(voc(), "v-a")
    with pytest.raises(VocabularyError, match="rejected"):
        review.merge(v, "v-a", "v-b")
    with pytest.raises(VocabularyError, match="rejected"):
        review.merge(v, "v-b", "v-a")


def test_two_rejected_entries_merge_as_rejected():
    v, _ = review.reject(voc(), "v-a")
    v, _ = review.reject(v, "v-b")
    v, _ = review.merge(v, "v-a", "v-b")
    assert v.get("v-a").status == "rejected"


def test_rename_to_a_proposed_alias_drops_it_from_proposed():
    v, _ = review.rename(voc(), "v-a", "Mum")
    assert v.get("v-a").proposed_aliases == []


def test_accept_takes_a_single_string_alias_whole():
    v, _ = review.accept(voc(), "v-a", aliases="Mum")
    assert v.get("v-a").aliases == ["Mara", "Mum"]


def test_operations_never_change_their_input():
    before = voc()
    review.merge(before, "v-a", "v-b")
    assert [e.id for e in before.entries] == ["v-a", "v-b", "v-c"]
