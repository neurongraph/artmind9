"""html images (spec 2026-12-18 §1): a local image at or below the page's folder and a data: URI
are exported and described; a remote src is never fetched; one outside the page's folder is
refused. Real docling HTML backend, no network."""
import base64
import io
import socket

import pytest

pytest.importorskip("docling")

from artmind.html_convert import convert_html


def _png(colour) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (12, 9), colour).save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("html conversion must not open a socket")

    monkeypatch.setattr(socket.socket, "connect", refuse)


def _page(tmp_path):
    site = tmp_path / "site"
    (site / "img").mkdir(parents=True)
    (site / "img" / "red.png").write_bytes(_png("red"))
    (tmp_path / "above.png").write_bytes(_png("blue"))
    data = "data:image/png;base64," + base64.b64encode(_png("green")).decode()
    page = site / "page.html"
    page.write_text(
        f'<html><body><p>one</p><img src="img/red.png" alt="local">'
        f'<p>two</p><img src="{data}" alt="inline">'
        f'<p>three</p><img src="https://example.com/x.png" alt="remote">'
        f'<p>four</p><img src="../above.png" alt="above"></body></html>', encoding="utf-8")
    return page


def test_local_and_data_images_are_exported_remote_and_outside_are_not(tmp_path, no_network):
    page = _page(tmp_path)
    md = tmp_path / "out" / "page.md"
    convert_html(page, md)
    body = md.read_text()
    exported = sorted((tmp_path / "out" / "page_artifacts").glob("*.png"))
    assert len(exported) == 2
    assert body.count("](page_artifacts/") == 2
    assert "remote" in body and "above" in body  # alt text kept for the two never loaded


def test_images_off_exports_nothing(tmp_path, no_network):
    page = _page(tmp_path)
    md = tmp_path / "out" / "page.md"
    convert_html(page, md, images=False)
    assert not list((tmp_path / "out" / "page_artifacts").glob("*.png"))


def test_ingest_describes_local_and_data_images_and_the_switch_turns_it_off(tmp_path, no_network, monkeypatch):
    from artmind import ingest as ing

    page = _page(tmp_path)
    monkeypatch.setattr(ing, "MARKDOWNS_DIR", tmp_path / "markdowns")
    ing.MARKDOWNS_DIR.mkdir()
    seen = []

    def fake_describe(image, model):
        seen.append(image.name)
        return f"DESC-{len(seen)}"

    monkeypatch.setattr(ing, "_describe_image", fake_describe)
    monkeypatch.setattr("artmind.image_descriptions.cache_dir", lambda *a, **k: tmp_path / "idc", raising=False)

    body, info = ing._convert_binary_via_docling(page, "m", key="page")
    assert body is not None, info
    assert "DESC-1" in body and "DESC-2" in body
    assert len(seen) == 2

    body, _ = ing._convert_binary_via_docling(page, "m", key="page2", describe_images=False)
    assert "DESC-" not in body and len(seen) == 2
    assert not list((ing.MARKDOWNS_DIR / "page2_artifacts").glob("*.png"))
