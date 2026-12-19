"""Text for a description (spec §5): read, or converted into a temp folder that is deleted.

No page check, no page repair, no staging, no `conversion.json`: an index needs a bounded
sample, not a document. With `images` off, docling exports no images at all, so no image can
reach a model; with `images: on` each exported image (and each image file) is described
through `ARTMIND_IMAGE_MODEL`, cached by the image's sha.

A pdf is read from its own text layer first (`pypdfium2`, pages in order, up to the sample
cap): no conversion, no OCR, no model download. Only a pdf whose text layer holds fewer than
`MIN_PDF_TEXT_CHARS` letters (a scan, a picture of a page) goes to docling, which may OCR it.
`images: on` sends every pdf to docling, since its images are exported there.

`docling` and `openpyxl` live in the `[ingest]` extra; callers check `needs_ingest_extra`
before converting anything.
"""

from __future__ import annotations

import csv
import io
import os
import shutil
import signal
import subprocess
import uuid
from contextlib import contextmanager
from functools import lru_cache
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

from artmind.index_lite.walk import TEXT_SUFFIXES

DOCLING_CLI_SUFFIXES = frozenset({".pdf", ".pptx"})
DOCX_SUFFIXES = frozenset({".docx"})
HTML_SUFFIXES = frozenset({".html", ".htm"})
TABLE_SUFFIXES = frozenset({".csv", ".xlsx", ".xlsm"})
IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".gif"})
AUDIO_SUFFIXES = frozenset({".wav", ".mp3", ".m4a", ".aac", ".ogg", ".flac"})
#: Old Office formats LibreOffice converts first: to .docx/.pptx (then the paths above) or
#: .xlsx (then the table sample). `.docm` (a macro .docx) and `.rtf` take the .doc path.
LEGACY_TARGET = {".doc": "docx", ".docm": "docx", ".rtf": "docx", ".dot": "docx",
                 ".ppt": "pptx", ".pps": "pptx", ".pot": "pptx",
                 ".xls": "xlsx", ".xlt": "xlsx"}
LEGACY_SUFFIXES = frozenset(LEGACY_TARGET)
#: Seconds LibreOffice may take for one file (`ARTMIND_INDEX_SOFFICE_TIMEOUT_S`).
SOFFICE_TIMEOUT_ENV = "ARTMIND_INDEX_SOFFICE_TIMEOUT_S"
DEFAULT_SOFFICE_TIMEOUT_S = 90
CONVERTED_SUFFIXES = DOCLING_CLI_SUFFIXES | DOCX_SUFFIXES | HTML_SUFFIXES
#: Rows of each sheet sampled after its header.
TABLE_ROWS = 5
#: Letters a pdf's text layer must hold to be described from it without docling.
MIN_PDF_TEXT_CHARS = 200

#: docling's limits for one file: an index needs the opening pages, not the document.
DOCLING_TIMEOUT_ENV = "ARTMIND_INDEX_DOCLING_TIMEOUT_S"
DEFAULT_DOCLING_TIMEOUT_S = 90
DOCLING_PAGES_ENV = "ARTMIND_INDEX_DOCLING_PAGES"
DEFAULT_DOCLING_PAGES = 5

#: Prefix of a name-only reason that is a reader's own failure (a bug, not the file): such rows
#: are read again when `READER_VERSION` moves past the one they were read with.
READER_FAILED = "could not be read"
#: Bump when a reader fix may turn an earlier "could not be read" into text.
READER_VERSION = 2

#: describe one image file → its description, or None (the caller's cached image call).
ImageDescriber = Callable[[Path], "str | None"]


@dataclass
class Converted:
    text: str | None            # None: nothing to describe from (name-only row)
    why: str | None = None      # why there is no text
    converted: bool = False     # a temp conversion ran
    image_calls: int = 0
    timed_out: bool = False     # docling ran past its timeout
    transient: bool = False     # a passing failure (timeout, OS read error): retry later


def kind_of(rel: str, *, images: bool) -> str:
    """What a file needs: text | convert | table | image | none (name-only)."""
    suffix = Path(rel).suffix.lower()
    if suffix in TEXT_SUFFIXES:
        return "text"
    if suffix in CONVERTED_SUFFIXES:
        return "convert"
    if suffix in TABLE_SUFFIXES:
        return "table"
    if suffix in LEGACY_SUFFIXES:
        return "legacy" if soffice() else "none"
    if suffix in IMAGE_SUFFIXES:
        return "image" if images else "none"
    return "none"


def needs_ingest_extra(kinds: set[str]) -> bool:
    return bool(kinds & {"convert", "table", "legacy"})


#: macOS LibreOffice, as `vault_doctor._MACOS_SOFFICE`.
MACOS_SOFFICE = "/Applications/LibreOffice.app/Contents/MacOS/soffice"


@lru_cache(maxsize=1)
def soffice() -> str | None:
    """LibreOffice's command, looked up as ingest does (`DOCLING_LIBREOFFICE_CMD`, PATH, the macOS
    app), once per process: `kind_of` asks for every file."""
    return (os.environ.get("DOCLING_LIBREOFFICE_CMD") or shutil.which("soffice") or shutil.which("libreoffice")
            or (MACOS_SOFFICE if os.path.isfile(MACOS_SOFFICE) else None))


def name_only_reason(rel: str, *, images: bool) -> str:
    suffix = Path(rel).suffix.lower()
    if suffix in AUDIO_SUFFIXES:
        return "audio is not transcribed for an index"
    if suffix in LEGACY_SUFFIXES:
        return f"a {suffix} needs LibreOffice: brew install --cask libreoffice (or set DOCLING_LIBREOFFICE_CMD)"
    if suffix in IMAGE_SUFFIXES and not images:
        return "image content is described only with `images: on`"
    return f"no reader for {suffix or 'files without a suffix'}"


def tmp_root() -> Path:
    import paths

    return Path(paths.LOGS_DIR) / "index-lite-tmp"


@contextmanager
def temp_dir() -> Iterator[Path]:
    """`logs/index-lite-tmp/<run id>/`, removed on the way out, also on failure (R3)."""
    path = tmp_root() / uuid.uuid4().hex[:12]
    path.mkdir(parents=True, exist_ok=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)
        try:
            tmp_root().rmdir()   # only when empty: another run may be using it
        except OSError:
            pass


def _read_text(path: Path, limit: int) -> str:
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read(limit)


def _pdf_text(path: Path, limit: int) -> str:
    """The pdf's text layer, pages in order, stopping once `limit` characters are read."""
    import pypdfium2

    pdf = pypdfium2.PdfDocument(str(path))
    try:
        parts: list[str] = []
        total = 0
        for index in range(len(pdf)):
            page = pdf[index]
            textpage = page.get_textpage()
            try:
                text = textpage.get_text_range().replace("\r\n", "\n").strip()
            finally:
                textpage.close()
                page.close()
            if text:
                parts.append(text)
                total += len(text) + 2
            if total >= limit:
                break
        return "\n\n".join(parts)[:limit]
    finally:
        pdf.close()


def _has_text(text: str, limit: int) -> bool:
    """Enough letters to describe from: `MIN_PDF_TEXT_CHARS`, or a third of a smaller cap."""
    return sum(c.isalpha() for c in text) >= min(MIN_PDF_TEXT_CHARS, limit // 3)


def _table_sample(path: Path, limit: int) -> str:
    """Per sheet: its name, the header row and the first rows, as text (never the whole table)."""
    lines: list[str] = []
    if path.suffix.lower() == ".csv":
        with open(path, encoding="utf-8", errors="replace", newline="") as f:
            rows = []
            for i, row in enumerate(csv.reader(io.StringIO(f.read(limit)))):
                if i > TABLE_ROWS:
                    break
                rows.append(row)
        lines.append(f"## {path.name}")
        lines += [" | ".join(r) for r in rows]
    else:
        from openpyxl import load_workbook

        book = load_workbook(path, read_only=True, data_only=True)
        try:
            for sheet in book.worksheets:
                lines.append(f"## Sheet: {sheet.title}")
                kept = 0
                for row in sheet.iter_rows(values_only=True):
                    cells = [str(v).strip() for v in row if v is not None and str(v).strip()]
                    if not cells:            # a blank row, or one made of empty cells
                        continue
                    lines.append(" | ".join(cells))
                    kept += 1
                    if kept > TABLE_ROWS:
                        break
                if sum(len(x) + 1 for x in lines) >= limit:
                    break
        finally:
            book.close()
    return "\n".join(lines)[:limit]


def soffice_timeout(env: dict | None = None) -> int:
    return _int_env(SOFFICE_TIMEOUT_ENV, DEFAULT_SOFFICE_TIMEOUT_S, 10, 3600, env)


class ConversionTimeout(RuntimeError):
    """A converter (docling, LibreOffice) ran past its timeout; its process group was killed."""


def _legacy_to_modern(source: Path, out_dir: Path) -> Path:
    """LibreOffice converts an old Office file into `out_dir` (.docx, .pptx or .xlsx), with its
    own profile so a running LibreOffice or a stale lock does not stop it. The source is never
    changed. Raises `ConversionTimeout` past `soffice_timeout()`."""
    cmd = soffice()
    if cmd is None:
        raise RuntimeError(name_only_reason(source.name, images=False))
    target = LEGACY_TARGET[source.suffix.lower()]
    work = out_dir / f"lo-{uuid.uuid4().hex[:8]}"
    work.mkdir(parents=True, exist_ok=True)
    argv = [cmd, f"-env:UserInstallation={(work / 'profile').as_uri()}", "--headless",
            "--convert-to", target, "--outdir", str(work), str(source)]
    timeout = soffice_timeout()
    try:
        code, out, err = _run_group(argv, out_dir, timeout)
    except ConversionTimeout:
        raise ConversionTimeout(f"LibreOffice took longer than {timeout}s") from None
    made = work / f"{source.stem}.{target}"
    if code != 0 or not made.exists():
        if is_encrypted_office(source):
            raise Unreadable("password-protected; LibreOffice cannot open it without the password")
        lines = [ln.strip() for ln in (err or out or "").splitlines()
                 if ln.strip() and "Task policy set failed" not in ln]   # macOS noise on every run
        raise Unreadable(f"LibreOffice could not open it: {(lines[-1] if lines else 'no output')[:200]}")
    return made


class Unreadable(RuntimeError):
    """A file no reader can open (password-protected, damaged): its message is the row's reason."""


def is_encrypted_office(path: Path) -> bool:
    """An old Office file that is password-protected: an .xls workbook with a FILEPASS record
    before its first sheet, or an OLE file holding an `EncryptedPackage` stream (an encrypted
    .docx/.xlsx/.pptx saved by Office). Reads at most the start of the file; never raises."""
    import struct

    try:
        with open(path, "rb") as f:
            head = f.read(1 << 20)
    except OSError:
        return False
    if not head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return False
    if "EncryptedPackage".encode("utf-16-le") in head:
        return True
    try:
        import olefile

        ole = olefile.OleFileIO(str(path))
    except Exception:
        return False
    try:
        if ole.exists("EncryptedPackage"):
            return True
        if not ole.exists("Workbook"):
            return False
        data = ole.openstream("Workbook").read(1 << 16)
    except Exception:
        return False
    finally:
        ole.close()
    i = 0
    while i + 4 <= len(data):
        kind, size = struct.unpack("<HH", data[i:i + 4])
        if kind == 0x002F:          # FILEPASS: the workbook is encrypted
            return True
        if kind == 0x0085:          # BOUNDSHEET: past the globals header, no FILEPASS
            return False
        i += 4 + size
    return False


def docling_timeout(env: dict | None = None) -> int:
    """Seconds one docling conversion may take (`ARTMIND_INDEX_DOCLING_TIMEOUT_S`, 10-3600)."""
    return _int_env(DOCLING_TIMEOUT_ENV, DEFAULT_DOCLING_TIMEOUT_S, 10, 3600, env)


def docling_pages(env: dict | None = None) -> int:
    """Pages docling converts from the start of a pdf or pptx (`ARTMIND_INDEX_DOCLING_PAGES`, 1-200):
    a description needs a sample, not the whole document."""
    return _int_env(DOCLING_PAGES_ENV, DEFAULT_DOCLING_PAGES, 1, 200, env)


def _int_env(name: str, default: int, low: int, high: int, env: dict | None) -> int:
    raw = (env if env is not None else os.environ).get(name)
    try:
        value = int(raw) if raw else default
    except ValueError:
        return default
    return max(low, min(value, high))


class DoclingTimeout(ConversionTimeout):
    """docling ran past `docling_timeout()`; its whole process group was killed."""


def _run_docling(argv: list[str], cwd: Path, timeout: int) -> tuple[int, str, str]:
    """docling under `_run_group`, offline once its models are cached (as ingest runs it:
    `docling_models.offline_env`), so a conversion never waits on huggingface.co."""
    from artmind import docling_models

    try:
        return _run_group(argv, cwd, timeout, docling_models.offline_env())
    except ConversionTimeout:
        raise DoclingTimeout(f"docling took longer than {timeout}s") from None


def _run_group(argv: list[str], cwd: Path, timeout: int, extra_env: dict | None = None) -> tuple[int, str, str]:
    """`argv` in its own process group, killed whole on timeout: `uv run` starts docling as a
    child (and soffice its own helpers), so killing the parent alone would leave the converter
    running (and holding its memory)."""
    env = {**os.environ, "NO_COLOR": "1", "TERM": "dumb", **(extra_env or {})}
    proc = subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            stdin=subprocess.DEVNULL, text=True, start_new_session=True)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.communicate()
        raise ConversionTimeout(f"took longer than {timeout}s") from None
    return proc.returncode, out, err


def _docling_cli(source: Path, out_dir: Path, *, images: bool) -> Path:
    """The docling CLI on a pdf or pptx, markdown and JSON into `out_dir`; the markdown's path.
    With images off, docling writes placeholders and exports no image. Only the first
    `docling_pages()` pages are converted, within `docling_timeout()` seconds."""
    import paths

    mode = "referenced" if images else "placeholder"
    argv = ["uv", "run", "docling", "--to", "md", "--to", "json", "--image-export-mode", mode,
            "--page-range", f"1-{docling_pages()}", "--output", str(out_dir), str(source)]
    code, out, err = _run_docling(argv, paths.PROJECT_ROOT, docling_timeout())
    md = out_dir / f"{source.stem}.md"
    if code != 0 or not md.exists():
        raise RuntimeError(f"docling failed on {source.name}: {(err or out or '').strip()[-300:]}")
    json_file = out_dir / f"{source.stem}.json"
    if json_file.exists():
        try:
            from docling_core.types.doc import DoclingDocument

            from artmind import docling_render

            doc = DoclingDocument.load_from_json(json_file)
            docling_render.tidy_tables(doc)
            md.write_text(docling_render.render_body(doc, notes=source.suffix.lower() == ".pptx"), encoding="utf-8")
        except Exception:
            pass   # docling's own markdown stays: a sample, not a document
    return md


def _convert(source: Path, out_dir: Path, *, images: bool) -> Path:
    """One converted markdown file in `out_dir` (the seam tests stub)."""
    suffix = source.suffix.lower()
    md = out_dir / f"{source.stem}.md"
    if suffix in DOCX_SUFFIXES:
        from artmind.docx_convert import convert_docx

        convert_docx(source, md, work_dir=out_dir)
        return md
    if suffix in HTML_SUFFIXES:
        from artmind.html_convert import convert_html

        convert_html(source, md, images=False)   # never fetches or exports an image
        return md
    return _docling_cli(source, out_dir, images=images)


def _with_image_descriptions(md: Path, text: str, describe_image: ImageDescriber) -> tuple[str, int]:
    """Each exported image's description put where its link was; (text, calls made)."""
    calls = 0
    for folder in sorted(md.parent.glob("*_artifacts")):
        for image in sorted(folder.iterdir()):
            if image.suffix.lower() not in IMAGE_SUFFIXES:
                continue
            description = describe_image(image)
            calls += 1
            if description:
                text += f"\n\n[Image {image.name}: {description}]"
    return text, calls


def _legacy_text(path: Path, out_dir: Path, *, limit: int) -> Converted:
    """An old Office file: LibreOffice to its modern form, then the .xlsx table sample or the
    .docx/.pptx conversion (no images: an index of old files needs their words)."""
    modern = _legacy_to_modern(path, out_dir)
    if modern.suffix == ".xlsx":
        return Converted(_table_sample(modern, limit), None, True)
    md = _convert(modern, out_dir, images=False)
    text = md.read_text(encoding="utf-8", errors="replace")
    return Converted(text[:limit] if text.strip() else None,
                     None if text.strip() else "the conversion held no text", True)


def text_for(path: Path, rel: str, out_dir: Path, *, limit: int, images: bool,
             describe_image: ImageDescriber | None = None) -> Converted:
    """The bounded text a description is made from. Never raises: a failure is a name-only row."""
    kind = kind_of(rel, images=images)
    try:
        if kind == "text":
            return Converted(_read_text(path, limit))
        if kind == "table":
            return Converted(_table_sample(path, limit))
        if kind == "image":
            assert describe_image is not None
            return Converted(describe_image(path), None, False, 1)
        if kind == "legacy":
            return _legacy_text(path, out_dir, limit=limit)
        layer = ""
        if kind == "convert" and path.suffix.lower() == ".pdf" and not images:
            try:
                layer = _pdf_text(path, limit)
            except Exception:
                layer = ""   # unreadable by pdfium: docling may still read it
            if _has_text(layer, limit):
                return Converted(layer)
        if kind == "convert":
            try:
                md = _convert(path, out_dir, images=images)
            except DoclingTimeout as exc:
                if layer.strip():   # a thin text layer beats no description at all
                    return Converted(layer, f"{exc}; described from its text layer", True, timed_out=True)
                raise
            text = md.read_text(encoding="utf-8", errors="replace")
            calls = 0
            if images and describe_image is not None and path.suffix.lower() not in HTML_SUFFIXES:
                text, calls = _with_image_descriptions(md, text, describe_image)
            return Converted(text[:limit] if text.strip() else None,
                             None if text.strip() else "the conversion held no text", True, calls)
    except ConversionTimeout as exc:
        return Converted(None, str(exc), True, timed_out=True, transient=True)
    except OSError as exc:      # a cloud drive's read timeout, a file gone mid-run
        return Converted(None, f"could not be read: {type(exc).__name__}: {str(exc)[:200]}", transient=True)
    except Unreadable as exc:
        return Converted(None, str(exc))
    except Exception as exc:
        return Converted(None, f"{READER_FAILED}: {type(exc).__name__}: {str(exc)[:200]}")
    return Converted(None, name_only_reason(rel, images=images))
