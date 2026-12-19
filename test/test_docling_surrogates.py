"""Lone surrogates (from an old .doc's symbol fonts, via LibreOffice) are removed before docling
saves the markdown, which would otherwise fail with `surrogates not allowed`."""

from types import SimpleNamespace

from artmind.docling_render import drop_surrogates


def test_lone_surrogates_are_removed_from_texts_and_cells():
    para = SimpleNamespace(text="Invented \ud83d clause", orig="Invented \udc00 clause")
    plain = SimpleNamespace(text="untouched", orig="untouched")
    cell = SimpleNamespace(text="cell \udfff")
    doc = SimpleNamespace(texts=[para, plain], tables=[SimpleNamespace(data=SimpleNamespace(table_cells=[cell]))])

    drop_surrogates(doc)

    assert para.text == "Invented  clause" and para.orig == "Invented  clause"
    assert plain.text == "untouched"
    assert cell.text == "cell "
    "\n".join([para.text, cell.text]).encode("utf-8")   # saves cleanly now


def test_a_document_without_texts_or_tables_is_left_alone():
    drop_surrogates(SimpleNamespace())
