"""An .html / .htm page converted to markdown through docling's HTML backend.

Converted in-process with docling's Python API, as a .docx is: the HTML
backend is a parser with no layout models, so there is no reason to start the
docling CLI. The body is laid out as for every format (`docling_render`):
tables tidied (a cell merged across columns written once, empty rows and
columns dropped), unpadded, every table a top-level block.

Images are never fetched (`fetch_images` stays off): a page's `<img>` may
point anywhere on the web, and ingesting a local file must not make network
requests. An image becomes its alt text and docling's `<!-- image -->`
placeholder; nothing is exported or described, inline `data:` images
included.

Needs docling (the `[ingest]` extra); imported on call.
"""

from pathlib import Path

from artmind.docling_render import normalise_tables, tidy_tables

HTML_SUFFIXES = frozenset({".html", ".htm"})

_converter = None


def _docling_converter():
    global _converter
    if _converter is None:
        from docling.datamodel.base_models import InputFormat
        from docling.document_converter import DocumentConverter

        _converter = DocumentConverter(allowed_formats=[InputFormat.HTML])
    return _converter


def convert_html(source: Path, md_file: Path) -> dict:
    """Convert `source` to `md_file` and return what the conversion did for
    conversion.json (nothing yet). Raises when docling fails."""
    from docling_core.types.doc.base import ImageRefMode

    doc = _docling_converter().convert(source).document
    tidy_tables(doc)
    md_file.parent.mkdir(parents=True, exist_ok=True)
    doc.save_as_markdown(
        md_file,
        artifacts_dir=Path(f"{md_file.stem}_artifacts"),
        image_mode=ImageRefMode.REFERENCED,
        compact_tables=True,
    )
    md_file.write_text(normalise_tables(md_file.read_text(encoding="utf-8")), encoding="utf-8")
    return {}
