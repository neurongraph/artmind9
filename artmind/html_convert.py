"""An .html / .htm page converted to markdown through docling's HTML backend.

Converted in-process with docling's Python API, as a .docx is: the HTML
backend is a parser with no layout models, so there is no reason to start the
docling CLI. The body is laid out as for every format (`docling_render`):
tables tidied (a cell merged across columns written once, empty rows and
columns dropped), unpadded, every table a top-level block.

Images: with `images` on (the default; the domain's `describe_note_images: false` turns it
off), a local `src` at or below the page's own folder and a `data:` URI are loaded and exported
to `<stem>_artifacts/`, then described like every exported picture. docling refuses an absolute
path and a `src` above the page's folder; a remote `src` is never fetched
(`enable_remote_fetch` off): it keeps its alt text and `<!-- image -->`.

Needs docling (the `[ingest]` extra); imported on call.
"""

from pathlib import Path

from artmind.docling_render import normalise_tables, tidy_tables

HTML_SUFFIXES = frozenset({".html", ".htm"})

_converters: dict = {}


def _docling_converter(source: Path | None):
    """A converter per page when images are loaded (its folder is where local images may come
    from), the shared one otherwise."""
    from docling.datamodel.base_models import InputFormat
    from docling.document_converter import DocumentConverter

    if source is None:
        if None not in _converters:
            _converters[None] = DocumentConverter(allowed_formats=[InputFormat.HTML])
        return _converters[None]
    from docling.datamodel.backend_options import HTMLBackendOptions
    from docling.document_converter import HTMLFormatOption

    options = HTMLBackendOptions(
        fetch_images=True, enable_local_fetch=True, enable_remote_fetch=False,
        source_uri=Path(source).resolve(),
    )
    return DocumentConverter(
        allowed_formats=[InputFormat.HTML],
        format_options={InputFormat.HTML: HTMLFormatOption(backend_options=options)},
    )


def convert_html(source: Path, md_file: Path, *, images: bool = True) -> dict:
    """Convert `source` to `md_file`; with `images`, local images at or below the page's folder and
    `data:` URIs are exported to `<md stem>_artifacts/` and linked (described afterwards by
    `ingest._describe_images`). Returns what conversion.json records. Raises when docling fails."""
    from docling_core.types.doc.base import ImageRefMode

    doc = _docling_converter(source if images else None).convert(source).document
    tidy_tables(doc)
    md_file.parent.mkdir(parents=True, exist_ok=True)
    doc.save_as_markdown(
        md_file,
        artifacts_dir=Path(f"{md_file.stem}_artifacts"),
        image_mode=ImageRefMode.REFERENCED,
        compact_tables=True,
    )
    md_file.write_text(normalise_tables(md_file.read_text(encoding="utf-8")), encoding="utf-8")
    loaded = sum(1 for p in doc.pictures if p.image is not None)
    return {"images_loaded": loaded} if images else {}
