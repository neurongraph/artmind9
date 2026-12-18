"""`html_convert.convert_html` with the real docling HTML backend (no models,
no network: the HTML backend is a parser, and images are never fetched)."""

import pytest

pytest.importorskip("docling")

from artmind.html_convert import convert_html

PAGE = """\
<!doctype html>
<html>
<head><title>Quarterly note</title><script>var x = 1;</script></head>
<body>
<h1>Quarterly note</h1>
<p>Revenue grew in Q3.</p>
<ul><li>First point</li><li>Second point</li></ul>
<table>
  <tr><th>Name</th><th>Value</th></tr>
  <tr><td>alpha</td><td>one</td></tr>
</table>
<p>After the table.</p>
<img src="https://example.invalid/pixel.png" alt="a chart">
</body>
</html>
"""


def test_an_html_page_becomes_markdown_with_its_headings_lists_and_tables(tmp_path):
    source = tmp_path / "note.html"
    source.write_text(PAGE, encoding="utf-8")
    md_file = tmp_path / "out" / "note.md"

    record = convert_html(source, md_file)

    body = md_file.read_text(encoding="utf-8")
    assert "# Quarterly note" in body
    assert "Revenue grew in Q3." in body
    assert "- First point" in body and "- Second point" in body
    assert "| Name | Value |\n| - | - |\n| alpha | one |" in body
    # every table is its own block
    assert "\n\n| Name | Value |" in body and "| alpha | one |\n\n" in body
    assert "var x" not in body
    assert record == {"images_loaded": 0}


def test_a_page_that_is_not_utf8_still_converts(tmp_path):
    source = tmp_path / "old.htm"
    source.write_bytes('<html><head><meta charset="latin-1"></head><body><p>Café crème.</p></body></html>'.encode("latin-1"))
    md_file = tmp_path / "old.md"

    convert_html(source, md_file)

    assert "Caf" in md_file.read_text(encoding="utf-8")
