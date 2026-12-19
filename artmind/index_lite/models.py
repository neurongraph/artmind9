"""index-lite's own provider and models (spec docs/superpowers/specs/2026-12-19-index-lite-local-model-design.md).

`resolve(env)` reads `ARTMIND_INDEX_LLM_PROVIDER` / `_MODEL` / `_URL` and
`ARTMIND_INDEX_IMAGE_PROVIDER` / `_MODEL` / `_URL`. With none set, index-lite uses the vault's
provider and models, as before. Each `Model.env` is the config a call is made with: the loaded
env with `ARTMIND_KG_LLM_PROVIDER` and `ARTMIND_KG_LLM_URL` replaced. A failed call is never
retried on another provider.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from urllib.parse import urlparse

PROVIDERS = ("ollama", "openrouter", "ibm_ica")
OLLAMA_DEFAULT_URL = "http://localhost:11434"
OLLAMA_IMAGE_DEFAULT = "gemma4:e4b"
_LOOPBACK = {"localhost", "127.0.0.1", "::1"}


class ModelConfigError(ValueError):
    """A provider name or model the index-lite keys cannot use; names the key."""


@dataclass(frozen=True)
class Model:
    provider: str
    model: str
    url: str | None
    env: dict = field(repr=False, compare=False, default_factory=dict)

    @property
    def local(self) -> bool:
        """Ollama on a loopback host with a model that runs on the machine."""
        if self.provider != "ollama":
            return False
        if "-cloud" in self.model or self.model.endswith(":cloud"):
            return False
        host = urlparse(self.url if "://" in (self.url or "") else f"http://{self.url}").hostname if self.url else None
        return host is None or host in _LOOPBACK

    def to_json(self) -> dict:
        return {"provider": self.provider, "model": self.model, "local": self.local}


@dataclass(frozen=True)
class Models:
    text: Model
    image: Model | None  # None: no usable image model (`image_error` says why)
    own: bool  # index-lite keys are set (False: the vault's provider)
    image_error: str | None = None

    def require_image(self) -> Model:
        if self.image is None:
            raise ModelConfigError(self.image_error or "no image model")
        return self.image


NUM_CTX_ENV = "ARTMIND_INDEX_OLLAMA_NUM_CTX"
DEFAULT_NUM_CTX = 8192


def num_ctx(env: dict | None = None) -> int:
    """The ollama context window index-lite's text calls load the model with
    (`ARTMIND_INDEX_OLLAMA_NUM_CTX`, 2048-131072, default 8192). A sample is a few thousand
    characters, so ollama's own default (up to the model's full context) only holds memory.
    Extraction's ollama calls never pass it."""
    raw = (env if env is not None else os.environ).get(NUM_CTX_ENV)
    try:
        value = int(raw) if raw else DEFAULT_NUM_CTX
    except ValueError:
        return DEFAULT_NUM_CTX
    return max(2048, min(value, 131072))


def _provider(env: dict, key: str, fallback: str) -> str:
    value = (env.get(key) or "").strip()
    if not value:
        return fallback
    if value not in PROVIDERS:
        raise ModelConfigError(f"{key}={value!r} is not a provider; use one of {', '.join(PROVIDERS)}")
    return value


def _call_env(env: dict, provider: str, url: str | None) -> dict:
    out = dict(env)
    out["ARTMIND_KG_LLM_PROVIDER"] = provider
    if url:
        out["ARTMIND_KG_LLM_URL"] = url
    else:
        out.pop("ARTMIND_KG_LLM_URL", None)
    return out


def _url(env: dict, provider: str, own_key: str, vault_provider: str, inherit: str | None = None) -> str | None:
    """The endpoint: the index key, else (same provider) the inherited or vault URL, else the
    provider's default. ibm_ica takes its base URL from its own keys, so None."""
    explicit = (env.get(own_key) or "").strip()
    if explicit:
        return explicit
    if inherit:
        return inherit
    if provider == "ibm_ica":
        return None
    if provider == vault_provider and env.get("ARTMIND_KG_LLM_URL"):
        return env["ARTMIND_KG_LLM_URL"]
    return OLLAMA_DEFAULT_URL if provider == "ollama" else None


def resolve(env: dict) -> Models:
    from utils.functions import resolve_llm_model

    vault_provider = env.get("ARTMIND_KG_LLM_PROVIDER", "ollama")
    text_provider = _provider(env, "ARTMIND_INDEX_LLM_PROVIDER", vault_provider)
    own_text = bool((env.get("ARTMIND_INDEX_LLM_PROVIDER") or "").strip())
    image_provider = _provider(env, "ARTMIND_INDEX_IMAGE_PROVIDER", text_provider)
    own = own_text or bool((env.get("ARTMIND_INDEX_IMAGE_PROVIDER") or "").strip())

    if own_text:
        # The provider's default, never the extraction model: a cloud model id is not on ollama.
        defaults = {k: v for k, v in env.items() if k != "ARTMIND_KG_LLM_MODEL"}
        defaults["ARTMIND_KG_LLM_PROVIDER"] = text_provider
        text_model = (env.get("ARTMIND_INDEX_LLM_MODEL") or "").strip() or resolve_llm_model(defaults)
    else:
        text_model = resolve_llm_model(env)
    text_url = _url(env, text_provider, "ARTMIND_INDEX_LLM_URL", vault_provider)

    image_model = (env.get("ARTMIND_INDEX_IMAGE_MODEL") or "").strip()
    image_error = None
    if not image_model:
        if image_provider == vault_provider and env.get("ARTMIND_IMAGE_MODEL"):
            image_model = env["ARTMIND_IMAGE_MODEL"]
        elif image_provider == "ollama":
            image_model = OLLAMA_IMAGE_DEFAULT
        else:
            image_error = (f"index-lite images go to {image_provider}, which has no default vision model; "
                           "set ARTMIND_INDEX_IMAGE_MODEL")
    inherit = text_url if image_provider == text_provider else None
    image_url = _url(env, image_provider, "ARTMIND_INDEX_IMAGE_URL", vault_provider, inherit=inherit)
    image = (Model(image_provider, image_model, image_url, _call_env(env, image_provider, image_url))
             if image_error is None else None)

    return Models(
        text=Model(text_provider, text_model, text_url, _call_env(env, text_provider, text_url)),
        image=image, own=own, image_error=image_error,
    )


def load() -> Models:
    from utils.functions import load_env

    return resolve(load_env())


def report(models: Models, *, images: bool) -> dict:
    """The `models` block of `index-lite run|status`: where content goes."""
    out = {"text": models.text.to_json(), "own": models.own}
    if images and models.image is not None:
        out["image"] = models.image.to_json()
    return out


def remote_warning(models: Models, *, images: bool) -> str | None:
    """One line when file content would leave the machine; None when every model used is local."""
    used = [("text", models.text)] + ([("image", models.image)] if images and models.image else [])
    remote = [(kind, m) for kind, m in used if not m.local]
    if not remote:
        return None
    named = ", ".join(f"{kind} to {m.provider} ({m.model})" for kind, m in remote)
    return (f"index-lite sends file samples off this machine: {named}; set ARTMIND_INDEX_LLM_PROVIDER=ollama "
            "in ~/.artmind/config.env to keep them local, or `llm: off` per root")
