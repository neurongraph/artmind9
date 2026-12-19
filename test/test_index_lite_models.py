"""index-lite's own provider and models (spec 2026-12-19-index-lite-local-model-design.md).

Invented model ids and folders; no provider is called."""

import json

import pytest
from click.testing import CliRunner

from artmind.cli import cli
from artmind.index_lite import describe, models, readme


CLOUD = {"ARTMIND_KG_LLM_PROVIDER": "ibm_ica", "ARTMIND_KG_LLM_MODEL": "cloud-text",
         "ARTMIND_IMAGE_MODEL": "cloud-vision", "ANTHROPIC_AUTH_TOKEN": "t"}


def test_unset_keys_keep_the_vault_provider_and_models():
    m = models.resolve(dict(CLOUD))

    assert (m.text.provider, m.text.model, m.own) == ("ibm_ica", "cloud-text", False)
    assert (m.image.provider, m.image.model) == ("ibm_ica", "cloud-vision")
    assert not m.text.local and not m.image.local


def test_one_key_makes_text_and_images_local_with_ollama_defaults():
    m = models.resolve({**CLOUD, "ARTMIND_INDEX_LLM_PROVIDER": "ollama"})

    # Never the extraction model: a cloud id does not exist on ollama.
    assert (m.text.provider, m.text.model, m.text.url) == ("ollama", "ministral-3:14b", "http://localhost:11434")
    assert (m.image.provider, m.image.model, m.image.url) == ("ollama", "gemma4:e4b", "http://localhost:11434")
    assert m.own and m.text.local and m.image.local
    # The call env routes to ollama, whatever the vault says.
    assert m.text.env["ARTMIND_KG_LLM_PROVIDER"] == "ollama"
    assert m.text.env["ARTMIND_KG_LLM_URL"] == "http://localhost:11434"
    assert CLOUD["ARTMIND_KG_LLM_PROVIDER"] == "ibm_ica"  # the input env is not changed


def test_explicit_models_and_urls_win():
    m = models.resolve({**CLOUD, "ARTMIND_INDEX_LLM_PROVIDER": "ollama", "ARTMIND_INDEX_LLM_MODEL": "small:8b",
                        "ARTMIND_INDEX_LLM_URL": "http://127.0.0.1:11500",
                        "ARTMIND_INDEX_IMAGE_MODEL": "eyes:4b"})

    assert (m.text.model, m.text.url) == ("small:8b", "http://127.0.0.1:11500")
    assert (m.image.model, m.image.url) == ("eyes:4b", "http://127.0.0.1:11500")  # image follows the text URL


def test_images_can_split_from_text():
    m = models.resolve({**CLOUD, "ARTMIND_INDEX_LLM_PROVIDER": "ollama", "ARTMIND_INDEX_IMAGE_PROVIDER": "ibm_ica"})

    assert m.text.local
    assert (m.image.provider, m.image.model, m.image.local) == ("ibm_ica", "cloud-vision", False)


def test_image_only_split_keeps_text_on_the_vault_provider():
    m = models.resolve({**CLOUD, "ARTMIND_INDEX_IMAGE_PROVIDER": "ollama"})

    assert (m.text.provider, m.text.model) == ("ibm_ica", "cloud-text")
    assert (m.image.provider, m.image.model, m.image.local) == ("ollama", "gemma4:e4b", True)
    assert m.own


def test_ollama_vault_url_is_inherited_by_a_local_index_provider():
    m = models.resolve({"ARTMIND_KG_LLM_PROVIDER": "ollama", "ARTMIND_KG_LLM_URL": "http://localhost:11999",
                        "ARTMIND_INDEX_LLM_PROVIDER": "ollama"})

    assert m.text.url == "http://localhost:11999"


def test_a_bad_provider_names_the_key():
    with pytest.raises(models.ModelConfigError, match="ARTMIND_INDEX_LLM_PROVIDER='olama'"):
        models.resolve({**CLOUD, "ARTMIND_INDEX_LLM_PROVIDER": "olama"})


def test_a_cloud_image_provider_with_no_model_is_refused_only_when_images_are_used():
    m = models.resolve({"ARTMIND_KG_LLM_PROVIDER": "ollama", "ARTMIND_INDEX_IMAGE_PROVIDER": "openrouter"})

    assert m.image is None and m.text.local
    with pytest.raises(models.ModelConfigError, match="ARTMIND_INDEX_IMAGE_MODEL"):
        m.require_image()


@pytest.mark.parametrize(("provider", "model", "url", "local"), [
    ("ollama", "m:8b", "http://localhost:11434", True),
    ("ollama", "m:8b", "http://[::1]:11434", True),
    ("ollama", "m:8b", None, True),
    ("ollama", "m:8b", "http://gpu-box.lan:11434", False),
    ("ollama", "gemma4:31b-cloud", "http://localhost:11434", False),
    ("ollama", "gpt-oss:120b-cloud", "http://localhost:11434", False),
    ("openrouter", "m", None, False),
    ("ibm_ica", "m", None, False),
])
def test_local_means_ollama_on_loopback_with_an_on_device_model(provider, model, url, local):
    assert models.Model(provider, model, url).local is local


def test_remote_warning_names_what_leaves():
    local = models.resolve({**CLOUD, "ARTMIND_INDEX_LLM_PROVIDER": "ollama"})
    assert models.remote_warning(local, images=True) is None

    cloud = models.resolve(dict(CLOUD))
    text = models.remote_warning(cloud, images=False)
    assert "text to ibm_ica (cloud-text)" in text and "image" not in text
    assert "image to ibm_ica" in models.remote_warning(cloud, images=True)


# ── the seams pass the index env to the provider call ─────────────────────────


@pytest.fixture
def local_index(monkeypatch):
    import utils.functions as uf

    monkeypatch.setattr(uf, "load_env", lambda: {**CLOUD, "ARTMIND_INDEX_LLM_PROVIDER": "ollama"})


def test_the_description_seam_calls_the_index_provider(local_index, monkeypatch):
    import artmind.extraction as extraction

    seen = {}

    def fake(model, prompt, call_type="chat", env=None, **kw):
        seen.update(model=model, provider=env["ARTMIND_KG_LLM_PROVIDER"], url=env["ARTMIND_KG_LLM_URL"])
        return "a line"

    monkeypatch.setattr(extraction, "call_llm", fake)
    assert describe._describe_llm(describe.text_model(), "p") == "a line"
    assert seen == {"model": "ministral-3:14b", "provider": "ollama", "url": "http://localhost:11434"}


def test_the_readme_seam_calls_the_index_provider(local_index, monkeypatch):
    import artmind.extraction as extraction

    seen = {}
    monkeypatch.setattr(extraction, "call_llm",
                        lambda model, prompt, call_type="chat", env=None, **kw: seen.update(p=env["ARTMIND_KG_LLM_PROVIDER"]) or "x")
    readme._readme_llm("ministral-3:14b", "p")
    assert seen == {"p": "ollama"}


def test_the_image_seam_calls_the_index_provider(local_index, monkeypatch, tmp_path):
    import artmind.extraction as extraction

    seen = {}

    def fake(image, model, prompt, timeout, env):
        seen.update(model=model, provider=env["ARTMIND_KG_LLM_PROVIDER"])
        return "a picture"

    monkeypatch.setattr(extraction, "describe_image", fake)
    image = tmp_path / "a.png"
    image.write_bytes(b"png")
    assert describe._describe_image_llm(describe.image_model(), image) == "a picture"
    assert seen == {"model": "gemma4:e4b", "provider": "ollama"}


def test_a_failed_local_call_is_not_retried_elsewhere(local_index, monkeypatch):
    import artmind.extraction as extraction

    providers = []

    def fake(model, prompt, call_type="chat", env=None, **kw):
        providers.append(env["ARTMIND_KG_LLM_PROVIDER"])
        raise ConnectionError("ollama is down")

    monkeypatch.setattr(extraction, "call_llm", fake)
    assert describe._describe_llm("ministral-3:14b", "p") is None
    assert providers == ["ollama"]


# ── the CLI reports where content goes ────────────────────────────────────────


@pytest.fixture
def vault(tmp_path, monkeypatch):
    import paths

    vault = tmp_path / "vault"
    (vault / ".artmind").mkdir(parents=True)
    (vault / ".artmind" / "vault.yaml").write_text("{}\n")
    monkeypatch.setattr(paths, "ARTMIND_VAULT_DIR", vault)
    monkeypatch.setattr(paths, "ARTMIND_HOME", vault / ".artmind")
    monkeypatch.setattr(paths, "LOGS_DIR", tmp_path / "logs")
    monkeypatch.setattr(describe, "_describe_llm", lambda m, p: "an invented file")
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.txt").write_text("invented")
    (vault / ".artmind" / "index_lite.yaml").write_text(f"roots:\n  - {{name: docs, path: '{docs}', mode: files}}\n")
    return vault


def _env(monkeypatch, env):
    import utils.functions as uf

    monkeypatch.setattr(uf, "load_env", lambda: env)


def _run(*args):
    return CliRunner().invoke(cli, ["index-lite", *args, "--compact"])


def test_run_reports_local_models_and_no_warning(vault, monkeypatch):
    _env(monkeypatch, {**CLOUD, "ARTMIND_INDEX_LLM_PROVIDER": "ollama"})

    out = _run("run")

    assert out.exit_code == 0, out.output
    data = json.loads(out.stdout)
    assert data["models"] == {"text": {"provider": "ollama", "model": "ministral-3:14b", "local": True}, "own": True}
    assert not any("off this machine" in w for w in data["warnings"])
    assert data["effect"]["llm"]["model"] == "ministral-3:14b"


def test_run_on_the_cloud_provider_warns(vault, monkeypatch):
    _env(monkeypatch, dict(CLOUD))

    data = json.loads(_run("run", "--dryRun").stdout)

    assert data["models"]["text"]["local"] is False
    assert any("off this machine" in w and "ibm_ica" in w for w in data["warnings"])


def test_status_reports_models_too(vault, monkeypatch):
    _env(monkeypatch, {**CLOUD, "ARTMIND_INDEX_LLM_PROVIDER": "ollama"})

    data = json.loads(_run("status").stdout)

    assert data["models"]["text"]["local"] is True


def test_a_bad_provider_fails_before_anything_is_read(vault, monkeypatch):
    _env(monkeypatch, {**CLOUD, "ARTMIND_INDEX_LLM_PROVIDER": "nope"})
    monkeypatch.setattr(describe, "_describe_llm", lambda m, p: (_ for _ in ()).throw(AssertionError("called")))

    out = _run("run")

    assert out.exit_code == 1
    assert "ARTMIND_INDEX_LLM_PROVIDER" in out.output and "nothing was indexed" in out.output
    assert not (vault / "Index").exists()
