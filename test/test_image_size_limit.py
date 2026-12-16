"""An image over the provider's inline limit is scaled down before it is sent (P9 finding:
a 7.7 MB slide image lost its description)."""
import base64
import io
import random

from PIL import Image

from artmind import llm_providers as lp


def _noisy_png(path, side):
    rnd = random.Random(7)
    img = Image.frombytes("RGB", (side, side), bytes(rnd.getrandbits(8) for _ in range(side * side * 3)))
    img.save(path, format="PNG")
    return path


def _decoded(url):
    head, b64 = url.split(",", 1)
    return head, base64.b64decode(b64)


def test_small_image_is_sent_as_is(tmp_path):
    p = _noisy_png(tmp_path / "small.png", 64)
    head, data = _decoded(lp._image_data_url(p))
    assert head == "data:image/png;base64" and data == p.read_bytes()


def test_large_image_is_scaled_to_fit(tmp_path, monkeypatch):
    p = _noisy_png(tmp_path / "big.png", 400)
    monkeypatch.setattr(lp, "MAX_IMAGE_BYTES", 60_000)
    assert p.stat().st_size > 60_000
    head, data = _decoded(lp._image_data_url(p))
    assert head == "data:image/jpeg;base64" and len(data) <= 60_000
    assert Image.open(io.BytesIO(data)).size[0] < 400


def test_unreadable_large_file_is_sent_unchanged(tmp_path, monkeypatch):
    p = tmp_path / "odd.png"
    p.write_bytes(b"not an image" * 10)
    monkeypatch.setattr(lp, "MAX_IMAGE_BYTES", 10)
    head, data = _decoded(lp._image_data_url(p))
    assert data == p.read_bytes()
