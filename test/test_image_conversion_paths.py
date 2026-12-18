"""Conversion paths for images, page renders, docling's models and legacy Word.

Spec docs/superpowers/specs/2026-12-17-image-conversion-study.md:
- a standalone image is described by the image model, never run through docling;
- docling's whole-page renders are never described (the body never links them);
- the docling CLI loads its models offline once they are cached;
- pdf conversion keeps docling's OCR (scanned pages need it);
- a .doc is converted to .docx by LibreOffice, then takes the .docx path;
- `ARTMIND_PREFER_IPV4` reorders resolved addresses, IPv4 first.
"""

import socket
from pathlib import Path

import pytest

from artmind import docling_models, net_prefs
from artmind import ingest as ing


@pytest.fixture
def conv(tmp_path, monkeypatch):
    md = tmp_path / "markdowns"
    md.mkdir()
    monkeypatch.setattr(ing, "MARKDOWNS_DIR", md)
    monkeypatch.setattr(ing, "LOGS_DIR", tmp_path / "logs")
    calls: list[str] = []

    def describe(image, model):
        calls.append(image.name)
        return f"described {image.name}"

    monkeypatch.setattr(ing, "_describe_image", describe)
    return tmp_path, calls


def _png(path: Path) -> Path:
    from PIL import Image

    Image.new("RGB", (8, 8), "white").save(path)
    return path


# ── 1. a standalone image goes to the image model, not docling ────────────────


@pytest.mark.parametrize("suffix", sorted(ing.STANDALONE_IMAGE_SUFFIXES))
def test_a_standalone_image_is_described_and_never_converted_by_docling(conv, monkeypatch, suffix):
    tmp, calls = conv
    src = tmp / f"diagram{suffix}"
    src.write_bytes(b"not really an image")
    monkeypatch.setattr(ing, "run_command", lambda *a, **k: pytest.fail("docling must not run"))

    body, info = ing._convert_binary_via_docling(src, "vision-model", key="diagram")

    assert body == f"described image{suffix}\n"
    assert calls == [f"image{suffix}"]
    assert info["conversion"]["converter"] == "image-model"
    assert info["conversion"]["model"] == "vision-model"
    assert ing._markdown_path("diagram").read_text() == body


def test_a_failed_image_description_fails_the_file(conv, monkeypatch):
    tmp, _ = conv
    src = _png(tmp / "diagram.png")
    monkeypatch.setattr(ing, "_describe_image", lambda image, model: None)
    monkeypatch.setattr(ing, "run_command", lambda *a, **k: pytest.fail("no OCR fallback"))

    body, info = ing._convert_binary_via_docling(src, "m", key="diagram")

    assert body is None
    assert info["status"] == "failed"


def test_a_reconverted_image_reuses_its_stored_description(conv):
    tmp, calls = conv
    src = _png(tmp / "diagram.png")
    ing._convert_binary_via_docling(src, "m", key="diagram")
    ing._convert_binary_via_docling(src, "m", key="diagram", reuse_image_descriptions=True)

    assert calls == ["image.png"]  # the second conversion made no call


def test_a_changed_image_is_described_again(conv):
    from PIL import Image

    tmp, calls = conv
    src = _png(tmp / "diagram.png")
    ing._convert_binary_via_docling(src, "m", key="diagram")
    Image.new("RGB", (9, 9), "black").save(src)
    ing._convert_binary_via_docling(src, "m", key="diagram", reuse_image_descriptions=True)

    assert calls == ["image.png", "image.png"]


def test_webp_is_ingestable(tmp_path):
    assert ing.is_supported(tmp_path / "pic.webp")


# ── 2. page renders are never described ───────────────────────────────────────


def test_page_renders_are_not_described(tmp_path):
    art = tmp_path / "doc_artifacts"
    art.mkdir()
    for name in (
        "page_000001_" + "a" * 64 + ".png",
        "page_000012_" + "b" * 64 + ".png",
        "image_000000_" + "c" * 64 + ".png",
        "image_000003_" + "d" * 64 + ".jpg",
        "notes.txt",
    ):
        (art / name).write_bytes(b"x")

    names = [p.name for p in ing._describable_artifacts(art)]

    assert names == ["image_000000_" + "c" * 64 + ".png", "image_000003_" + "d" * 64 + ".jpg"]


def test_a_pdf_conversion_describes_only_the_linked_pictures(conv, monkeypatch):
    tmp, calls = conv
    src = tmp / "report.pdf"
    src.write_bytes(b"%PDF fake")
    picture = "image_000000_" + "c" * 64 + ".png"
    page = "page_000001_" + "a" * 64 + ".png"

    def fake_run(cmd, cwd=None, **kwargs):
        art = ing._artifacts_dir("report")
        art.mkdir(parents=True, exist_ok=True)
        (art / picture).write_bytes(b"x")
        (art / page).write_bytes(b"x")
        ing._markdown_path("report").write_text(f"Text.\n\n![Image](report_artifacts/{picture})\n")
        return 0, "", ""

    monkeypatch.setattr(ing, "run_command", fake_run)
    monkeypatch.setattr(ing, "_render_from_docling_json", lambda *a, **k: None)
    monkeypatch.setattr(docling_models, "offline_env", lambda env=None: {})

    body, _ = ing._convert_binary_via_docling(src, "m", key="report")

    assert calls == [picture]
    assert f"described {picture}" in body


# ── 3. docling's models load offline once cached ──────────────────────────────


def _pdf_run(conv, monkeypatch, offline: dict) -> dict:
    tmp, _ = conv
    src = tmp / "report.pdf"
    src.write_bytes(b"%PDF fake")
    seen: dict = {}

    def fake_run(cmd, cwd=None, **kwargs):
        seen.update(kwargs, cmd=cmd)
        ing._markdown_path("report").write_text("Text.\n")
        return 0, "", ""

    monkeypatch.setattr(ing, "run_command", fake_run)
    monkeypatch.setattr(ing, "_render_from_docling_json", lambda *a, **k: None)
    monkeypatch.setattr(docling_models, "offline_env", lambda env=None: offline)
    _, info = ing._convert_binary_via_docling(src, "m", key="report")
    seen["record"] = info["conversion"]
    return seen


def test_cached_models_run_docling_offline(conv, monkeypatch):
    seen = _pdf_run(conv, monkeypatch, {"HF_HUB_OFFLINE": "1"})
    assert seen["extra_env"] == {"HF_HUB_OFFLINE": "1"}
    assert seen["record"]["models_offline"] is True


def test_missing_models_run_docling_online(conv, monkeypatch):
    seen = _pdf_run(conv, monkeypatch, {})
    assert "extra_env" not in seen
    assert seen["record"]["models_offline"] is False


@pytest.fixture
def fresh_models(monkeypatch):
    docling_models._reset()
    yield
    docling_models._reset()


def test_offline_env_needs_every_model_cached(monkeypatch, fresh_models):
    monkeypatch.setattr(docling_models, "pipeline_models", lambda: [("a/layout", "main"), ("a/table", "v1")])
    monkeypatch.setattr(docling_models, "_cached", lambda repo, rev: repo == "a/layout")
    assert docling_models.offline_env({"ARTMIND_DOCLING_OFFLINE": "auto"}) == {}


def test_offline_env_when_all_cached(monkeypatch, fresh_models):
    monkeypatch.setattr(docling_models, "pipeline_models", lambda: [("a/layout", "main"), ("a/table", "v1")])
    monkeypatch.setattr(docling_models, "_cached", lambda repo, rev: True)
    assert docling_models.offline_env({"ARTMIND_DOCLING_OFFLINE": "auto"}) == {"HF_HUB_OFFLINE": "1"}


def test_offline_env_stays_online_when_docling_cannot_name_its_models(monkeypatch, fresh_models):
    monkeypatch.setattr(docling_models, "pipeline_models", lambda: [])
    assert docling_models.offline_env({"ARTMIND_DOCLING_OFFLINE": "auto"}) == {}


@pytest.mark.parametrize("mode,cached,expected", [
    ("off", True, {}),
    ("on", False, {"HF_HUB_OFFLINE": "1"}),
    ("auto", True, {"HF_HUB_OFFLINE": "1"}),
])
def test_offline_env_setting(monkeypatch, fresh_models, mode, cached, expected):
    monkeypatch.setattr(docling_models, "pipeline_models", lambda: [("a/layout", "main")])
    monkeypatch.setattr(docling_models, "_cached", lambda repo, rev: cached)
    assert docling_models.offline_env({"ARTMIND_DOCLING_OFFLINE": mode}) == expected


def test_pipeline_models_names_the_layout_and_table_models():
    models = docling_models.pipeline_models()
    repos = [r for r, _ in models]
    assert any("layout" in r for r in repos)
    assert "docling-project/docling-models" in repos


# ── 4. pdf conversion keeps docling's OCR ─────────────────────────────────────


def test_the_docling_command_does_not_turn_ocr_off():
    cmd = ing._docling_command(Path("/x/report.pdf"))
    assert "--no-ocr" not in cmd
    assert "--image-export-mode referenced" in cmd


# ── 7. a .doc goes through LibreOffice to the .docx path ──────────────────────


def test_a_doc_is_ingestable(tmp_path):
    assert ing.is_supported(tmp_path / "letter.doc")


def test_a_doc_without_libreoffice_fails_naming_the_fix(conv, monkeypatch):
    tmp, _ = conv
    src = tmp / "letter.doc"
    src.write_bytes(b"\xd0\xcf\x11\xe0")
    monkeypatch.setattr(ing, "_soffice", lambda: None)

    body, info = ing._convert_binary_via_docling(src, "m", key="letter")

    assert body is None
    assert info["status"] == "failed"


def test_a_doc_without_libreoffice_says_how_to_install_it(conv, monkeypatch):
    tmp, _ = conv
    src = tmp / "letter.doc"
    src.write_bytes(b"x")
    monkeypatch.setattr(ing, "_soffice", lambda: None)

    code, _, err = ing._convert_doc_via_libreoffice(src, tmp / "out.md", {})

    assert code == 1
    assert "libreoffice" in err.lower()


def test_a_doc_is_converted_to_docx_then_takes_the_docx_path(conv, monkeypatch):
    tmp, _ = conv
    src = tmp / "letter.doc"
    src.write_bytes(b"x")
    sent: dict = {}

    def fake_run(argv, timeout=None, **kwargs):
        sent["argv"] = argv
        outdir = Path(argv[argv.index("--outdir") + 1])
        (outdir / "letter.docx").write_bytes(b"PK")
        return 0, "", ""

    def fake_docx(docx, md_file, record):
        sent["docx"] = docx.name
        md_file.write_text("# Letter\n")
        record["comments"] = 0
        return 0, "", ""

    monkeypatch.setattr(ing, "_soffice", lambda: "/opt/soffice")
    monkeypatch.setattr(ing, "run_command", fake_run)
    monkeypatch.setattr(ing, "_convert_docx_in_process", fake_docx)

    body, info = ing._convert_binary_via_docling(src, "m", key="letter")

    assert body.strip() == "# Letter"
    argv = sent["argv"]
    assert argv[0] == "/opt/soffice"
    assert argv[argv.index("--convert-to") + 1] == "docx"
    assert "--headless" in argv
    assert any(a.startswith("-env:UserInstallation=") for a in argv)
    assert sent["docx"] == "letter.docx"
    assert info["conversion"]["converter"] == "libreoffice+docx"
    assert info["conversion"]["converted_from"] == "doc"


def test_a_doc_libreoffice_could_not_convert_fails(conv, monkeypatch):
    tmp, _ = conv
    src = tmp / "letter.doc"
    src.write_bytes(b"x")
    monkeypatch.setattr(ing, "_soffice", lambda: "/opt/soffice")
    monkeypatch.setattr(ing, "run_command", lambda *a, **k: (0, "", ""))  # wrote nothing

    body, info = ing._convert_binary_via_docling(src, "m", key="letter")

    assert body is None
    assert info["status"] == "failed"


# ── 6. ARTMIND_PREFER_IPV4 ────────────────────────────────────────────────────

V6 = (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::1", 443, 0, 0))
V4 = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 443))


@pytest.fixture
def resolver(monkeypatch):
    monkeypatch.setattr(net_prefs, "_original", lambda *a, **k: [V6, V4])
    monkeypatch.setattr(socket, "getaddrinfo", net_prefs._original)
    monkeypatch.setattr(net_prefs, "_installed", False)
    yield
    net_prefs.apply("0")


@pytest.mark.parametrize("value,expected", [
    (None, (False, None)), ("", (False, None)), ("0", (False, None)), ("off", (False, None)),
    ("1", (True, None)), ("on", (True, None)), ("all", (True, None)),
    ("Gateway.Example.com, huggingface.co.", (True, frozenset({"gateway.example.com", "huggingface.co"}))),
])
def test_parse_prefer_ipv4(value, expected):
    assert net_prefs.parse(value) == expected


def test_prefer_ipv4_puts_ipv4_first_and_keeps_ipv6(resolver):
    assert net_prefs.apply("1") is True
    assert socket.getaddrinfo("gateway.example.com", 443) == [V4, V6]


def test_prefer_ipv4_off_changes_nothing(resolver):
    assert net_prefs.apply("0") is False
    assert socket.getaddrinfo("gateway.example.com", 443) == [V6, V4]


def test_prefer_ipv4_for_listed_hosts_only(resolver):
    net_prefs.apply("example.com")
    assert socket.getaddrinfo("gateway.example.com", 443) == [V4, V6]
    assert socket.getaddrinfo("other.org", 443) == [V6, V4]


def test_prefer_ipv4_leaves_an_explicit_family_alone(resolver):
    net_prefs.apply("1")
    assert socket.getaddrinfo("gateway.example.com", 443, socket.AF_INET6) == [V6, V4]


def test_prefer_ipv4_with_only_ipv6_keeps_ipv6(monkeypatch, resolver):
    monkeypatch.setattr(net_prefs, "_original", lambda *a, **k: [V6])
    net_prefs.apply("1")
    assert socket.getaddrinfo("v6only.example.com", 443) == [V6]
