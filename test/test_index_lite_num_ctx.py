"""index-lite's ollama calls load the model with a small context (`num_ctx`); extraction's
ollama calls never pass one, so they keep ollama's own context."""

from unittest.mock import MagicMock, patch

import pytest

from artmind.extraction import call_llm
from artmind.index_lite import describe, models, readme
from artmind.llm_providers import call_llm_ollama


@pytest.mark.parametrize("raw, want", [(None, 8192), ("x", 8192), ("100", 2048), ("16384", 16384), ("999999", 131072)])
def test_num_ctx_reads_its_variable_within_bounds(raw, want):
    assert models.num_ctx({} if raw is None else {models.NUM_CTX_ENV: raw}) == want


def test_ollama_sends_num_ctx_only_when_given():
    client = MagicMock()
    client.chat.return_value.message.content = "ok"
    with patch("artmind.llm_providers._ollama_client", return_value=client):
        call_llm_ollama("m", "p", 10)
        call_llm_ollama("m", "p", 10, num_ctx=4096)
    first, second = (c.kwargs["options"] for c in client.chat.call_args_list)
    assert "num_ctx" not in first
    assert second["num_ctx"] == 4096


def test_extraction_calls_pass_no_num_ctx():
    with patch("artmind.extraction.load_env", return_value={}), \
         patch("artmind.extraction.call_llm_ollama", return_value="hi") as ollama:
        call_llm("some-model", "prompt", call_type="entities")
    assert "num_ctx" not in ollama.call_args.kwargs


@pytest.mark.parametrize("seam", ["describe", "readme"])
def test_index_lite_calls_pass_the_capped_context(seam, monkeypatch):
    env = {"ARTMIND_KG_LLM_PROVIDER": "ollama", models.NUM_CTX_ENV: "6000"}
    loaded = MagicMock()
    loaded.text.env = env
    monkeypatch.setattr(models, "load", lambda: loaded)
    import artmind.extraction as extraction

    sent = {}
    monkeypatch.setattr(extraction, "call_llm", lambda *a, **kw: sent.update(kw) or "An invented file.")
    if seam == "describe":
        describe._describe_llm("m", "prompt")
    else:
        readme._readme_llm("m", "prompt")
    assert sent["num_ctx"] == 6000
