"""The image description cache: one description per image content (spec 2026-12-18 §1)."""
import json

import pytest

import artmind.ingest as ing
from artmind import image_descriptions as idesc


@pytest.fixture
def calls(monkeypatch):
    seen: list[str] = []

    def describe(image, model):
        seen.append(image.name)
        return f"a picture ({model})"

    monkeypatch.setattr(ing, "_describe_image", describe)
    return seen


def _img(path, colour="white"):
    from PIL import Image

    Image.new("RGB", (6, 6), colour).save(path)
    return path


def test_the_same_bytes_under_two_names_make_one_call(tmp_path, calls):
    a = _img(tmp_path / "a.png")
    b = tmp_path / "b.png"
    b.write_bytes(a.read_bytes())

    assert idesc.describe(a, "m") == "a picture (m)"
    assert idesc.describe(b, "m") == "a picture (m)"
    assert calls == ["a.png"]


def test_a_model_change_makes_a_new_call(tmp_path, calls):
    a = _img(tmp_path / "a.png")
    idesc.describe(a, "m1")
    assert idesc.describe(a, "m2") == "a picture (m2)"
    assert calls == ["a.png", "a.png"]


def test_a_prompt_version_change_makes_a_new_call(tmp_path, calls, monkeypatch):
    a = _img(tmp_path / "a.png")
    idesc.describe(a, "m")
    monkeypatch.setattr(idesc, "IMAGE_PROMPT_VERSION", idesc.IMAGE_PROMPT_VERSION + 1)
    idesc.describe(a, "m")
    assert len(calls) == 2


def test_a_failed_call_stores_nothing(tmp_path, monkeypatch):
    a = _img(tmp_path / "a.png")
    monkeypatch.setattr(ing, "_describe_image", lambda image, model: None)
    assert idesc.describe(a, "m") is None
    assert list(idesc.cache_dir().glob("*.json")) == []


def test_lookup_reads_the_cache_and_never_calls(tmp_path, calls, monkeypatch):
    a = _img(tmp_path / "a.png")
    sha = idesc.image_sha(a)
    assert idesc.lookup(sha, "m") is None
    idesc.describe(a, "m")
    monkeypatch.setattr(ing, "_describe_image", lambda *x: pytest.fail("lookup must not call"))
    assert idesc.lookup(sha, "m") == "a picture (m)"
    assert idesc.lookup(sha, "other") is None


def test_the_cache_lives_under_the_data_dir(tmp_path, monkeypatch):
    import paths

    monkeypatch.setattr(paths, "ARTMIND_DATA_DIR", tmp_path / "data")
    # conftest points cache_dir at a tmp folder; use the real location for this test
    monkeypatch.setattr(idesc, "cache_dir", idesc._default_cache_dir)
    monkeypatch.setattr(ing, "_describe_image", lambda image, model: "d")
    assert idesc._default_cache_dir() == tmp_path / "data" / "image_descriptions"
    a = _img(tmp_path / "a.png")
    idesc.describe(a, "m")
    [entry] = (tmp_path / "data" / "image_descriptions").glob("*.json")
    stored = json.loads(entry.read_text())
    assert stored["description"] == "d" and stored["model"] == "m"
    assert stored["prompt_version"] == idesc.IMAGE_PROMPT_VERSION and stored["described_at"]


def test_image_sha_is_memoised_and_reread_when_the_file_changes(tmp_path, monkeypatch):
    import os

    from PIL import Image

    p = tmp_path / "a.png"
    Image.new("RGB", (3, 3), "red").save(p)
    from pathlib import Path

    reads = []
    real = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda self: reads.append(self) or real(self))
    first = idesc.image_sha(p)
    assert idesc.image_sha(p) == first and len(reads) == 1, "memoised"
    Image.new("RGB", (3, 3), "blue").save(p)
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))
    assert idesc.image_sha(p) != first
