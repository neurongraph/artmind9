import base64
import json
import re
import mimetypes
import os
from datetime import datetime, timezone
from pathlib import Path

import ollama
import openai
from loguru import logger

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

# Client SDKs (ollama.Client, openai.OpenAI) each open their own HTTP connection
# pool on construction. Building a new one per call leaks file descriptors until
# the process hits its fd limit, so callers below are cached and reused per
# (api_key, base_url, timeout) / timeout combination.
_openrouter_clients: dict[tuple[str, str, int], openai.OpenAI] = {}
_ollama_clients: dict[tuple[str | None, int], ollama.Client] = {}
_ollama_embed_clients: dict[str | None, ollama.Client] = {}

# (base_url, model) pairs whose endpoint rejected `temperature`. Newer Claude
# models (Haiku 5.5 and the other 5.x) accept only the default sampling values
# and answer a `temperature=0` request with a 400, so after the first rejection
# calls to that pair simply leave it out.
_no_temperature: set[tuple[str, str]] = set()

# (base_url, model) -> the largest `max_tokens` that endpoint accepts, learned
# from a 400 that refused a larger one (0: it refuses the parameter outright, so
# none is sent). Persisted and expired with the temperature refusals.
_max_tokens_limit: dict[tuple[str, str], int] = {}

# The learned refusals, persisted so each new `artmind` process (every CLI call
# is one) does not pay a failed request and print the warning again (spec
# 2026-10-22 §5.2). Entries expire, so a provider that changes is re-probed.
_CAPABILITY_TTL_S = 30 * 86400
_capabilities_loaded = False


def _capabilities_path() -> Path:
    import paths

    return Path(paths.LOGS_DIR) / "llm_capabilities.json"


def _read_capabilities() -> dict:
    try:
        data = json.loads(_capabilities_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _load_capabilities() -> None:
    """Fold unexpired persisted refusals into `_no_temperature` and
    `_max_tokens_limit`, once per process."""
    global _capabilities_loaded
    if _capabilities_loaded:
        return
    _capabilities_loaded = True
    now = datetime.now(timezone.utc).timestamp()
    for key, entry in _read_capabilities().items():
        if not isinstance(key, str) or not isinstance(entry, dict):
            continue
        url, sep, model = key.rpartition("|")
        try:
            learned = datetime.fromisoformat(str(entry.get("learned_at"))).timestamp()
        except (ValueError, OverflowError):
            continue
        if not sep or now - learned > _CAPABILITY_TTL_S:
            continue
        if entry.get("no_temperature"):
            _no_temperature.add((url, model))
        limit = entry.get("max_tokens_limit")
        if isinstance(limit, int) and not isinstance(limit, bool) and limit >= 0:
            _max_tokens_limit[(url, model)] = limit


def temperature_not_pinned(model: str, env: dict) -> bool:
    """Has this endpoint refused `temperature=0` for `model`? Known from this
    process or from an earlier one (`llm_capabilities.json`). Such a model's
    extraction is not reproducible, and the one-time warning of the refusal
    scrolled by in whichever run learned it -- so a run says so up front."""
    _load_capabilities()
    url = env.get("ARTMIND_KG_LLM_URL") or OPENROUTER_BASE_URL
    return (url, model) in _no_temperature


def _remember_no_temperature(kind: tuple[str, str]) -> None:
    _remember_capability(kind, no_temperature=True)


def _remember_capability(kind: tuple[str, str], **learned) -> None:
    """Persist one learned refusal, merged into what is already known of this
    endpoint and model; never raises (a read-only run folder just re-learns)."""
    path = _capabilities_path()
    data = _read_capabilities()
    entry = data.get(f"{kind[0]}|{kind[1]}")
    entry = dict(entry) if isinstance(entry, dict) else {}
    entry.update(learned, learned_at=datetime.now(timezone.utc).isoformat())
    data[f"{kind[0]}|{kind[1]}"] = entry
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        logger.debug("could not persist the capabilities of {}: {}", kind, exc)


def _reset_clients() -> None:
    """Drop cached SDK clients and learned model limits. Intended for test isolation only."""
    global _capabilities_loaded
    _openrouter_clients.clear()
    _no_temperature.clear()
    _max_tokens_limit.clear()
    _capabilities_loaded = False
    _capabilities_path().unlink(missing_ok=True)
    _ollama_clients.clear()
    _ollama_embed_clients.clear()


def _openrouter_client(env: dict, timeout: int) -> openai.OpenAI:
    api_key = env.get("ARTMIND_OPENROUTER_API_KEY")
    if not api_key:
        raise RuntimeError(
            "ARTMIND_KG_LLM_PROVIDER=openrouter requires ARTMIND_OPENROUTER_API_KEY to be set"
        )
    base_url = env.get("ARTMIND_KG_LLM_URL") or OPENROUTER_BASE_URL
    key = (api_key, base_url, timeout)
    client = _openrouter_clients.get(key)
    if client is None:
        client = openai.OpenAI(api_key=api_key, base_url=base_url, timeout=timeout)
        _openrouter_clients[key] = client
    return client


def _ollama_client(timeout: int, host: str | None = None) -> ollama.Client:
    key = (host, timeout)
    client = _ollama_clients.get(key)
    if client is None:
        client = ollama.Client(host=host, timeout=timeout)
        _ollama_clients[key] = client
    return client


def _ollama_embed_client(host: str | None = None) -> ollama.Client:
    # Separate cache from _ollama_client: embed calls carry no timeout (the
    # SDK's own default applies), so they're keyed on host alone.
    client = _ollama_embed_clients.get(host)
    if client is None:
        client = ollama.Client(host=host)
        _ollama_embed_clients[host] = client
    return client


#: Most raw bytes of one image sent inline: providers cap an image at 5 MB of base64 (Bedrock
#: through LiteLLM refused a 7.7 MB slide image, P9), and base64 is 4/3 of the raw size.
MAX_IMAGE_BYTES = 3_700_000


def _fit_image(data: bytes, limit: int | None = None) -> tuple[bytes, str] | None:
    """`data` re-encoded as JPEG, scaled down until it fits `limit`; None when Pillow cannot
    read it (the caller sends the original and the provider decides)."""
    import io

    limit = MAX_IMAGE_BYTES if limit is None else limit
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception:  # noqa: BLE001 - not an image Pillow reads
        return None
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    scale = 1.0
    for _ in range(12):
        size = (max(1, int(img.width * scale)), max(1, int(img.height * scale)))
        out = io.BytesIO()
        (img if scale == 1.0 else img.resize(size, Image.LANCZOS)).save(out, format="JPEG", quality=85)
        if out.tell() <= limit:
            return out.getvalue(), "image/jpeg"
        scale *= 0.75
    return None


def _image_data_url(image: Path) -> str:
    mime = mimetypes.guess_type(image.name)[0] or "application/octet-stream"
    data = image.read_bytes()
    if len(data) > MAX_IMAGE_BYTES:
        fitted = _fit_image(data)
        if fitted:
            data, mime = fitted
    b64 = base64.b64encode(data).decode("ascii")
    return f"data:{mime};base64,{b64}"


class TruncatedText(str):
    """A completion the provider stopped at its output-token limit
    (`finish_reason`/`done_reason` "length"). Still a `str`, so a caller that
    does not care reads it as before; `extract_with_retry` checks for it
    instead of letting `json_repair` close the cut-off JSON silently."""


def _text(content: str | None, stop_reason: str | None) -> str:
    text = (content or "").strip()
    return TruncatedText(text) if stop_reason == "length" else text


def _first_choice_content(response) -> str:
    if not response.choices:
        err = getattr(response, "error", None)
        raise RuntimeError(f"OpenRouter returned no completion choices: {err or response}")
    choice = response.choices[0]
    return _text(choice.message.content, getattr(choice, "finish_reason", None))


def call_llm_ollama(
    model: str, prompt: str, timeout: int, host: str | None = None, max_tokens: int | None = None,
    num_ctx: int | None = None,
) -> str:
    """`max_tokens` caps the answer (`num_predict`); None = the model's default.
    `num_ctx` sets the context window ollama loads the model with; None = ollama's own
    (the server's `OLLAMA_CONTEXT_LENGTH` or the model's). A different value reloads the model."""
    options = {"temperature": 0}
    if max_tokens:
        options["num_predict"] = max_tokens
    if num_ctx:
        options["num_ctx"] = num_ctx
    response = _ollama_client(timeout, host).chat(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        options=options,
    )
    return _text(response.message.content, getattr(response, "done_reason", None))


def call_llm_openrouter(
    model: str, prompt: str, timeout: int, env: dict, max_retries: int | None = None,
    max_tokens: int | None = None,
) -> str:
    """`max_retries` overrides the SDK's own (default 2, which also retries a
    timeout -- so one hung request can cost 3x `timeout` before it raises).
    `max_tokens` caps the answer; None leaves it to the endpoint's default.
    An answer cut off at that limit comes back as a `TruncatedText`."""
    client = _openrouter_client(env, timeout)
    if max_retries is not None:
        client = client.with_options(max_retries=max_retries)
    _load_capabilities()
    kind = (env.get("ARTMIND_KG_LLM_URL") or OPENROUTER_BASE_URL, model)
    request = {"model": model, "messages": [{"role": "user", "content": prompt}]}
    if max_tokens:
        limit = _max_tokens_limit.get(kind)
        capped = max_tokens if limit is None else min(max_tokens, limit)
        if capped:
            request["max_tokens"] = capped
    if kind not in _no_temperature:
        request["temperature"] = 0  # reproducible extraction where the model allows it
    # At most one adjustment per parameter: a refused temperature, then a
    # refused max_tokens (each learned once and remembered), then the call.
    for _ in range(3):
        try:
            return _first_choice_content(client.chat.completions.create(**request))
        except openai.BadRequestError as exc:
            if "temperature" in request and _rejects_temperature(exc):
                _no_temperature.add(kind)
                _remember_no_temperature(kind)
                logger.warning(
                    "{} does not accept temperature=0 ({}); calling it without a temperature "
                    "from now on, so its output is no longer pinned to be reproducible",
                    model, exc.message,
                )
                del request["temperature"]
                continue
            limit = _max_tokens_refusal(exc, request.get("max_tokens")) if "max_tokens" in request else None
            if limit is None:
                raise
            _max_tokens_limit[kind] = limit
            _remember_capability(kind, max_tokens_limit=limit)
            logger.warning(
                "{} does not accept max_tokens={} ({}); using {} from now on",
                model, request["max_tokens"], exc.message, limit or "the endpoint's default",
            )
            if limit:
                request["max_tokens"] = limit
            else:
                del request["max_tokens"]
    return _first_choice_content(client.chat.completions.create(**request))


def _max_tokens_refusal(exc: Exception, asked: int | None) -> int | None:
    """Is this 400 the endpoint refusing our `max_tokens`? Then the largest value
    it names below what was asked (Anthropic: "max_tokens: 64001 > 64000, which is
    the maximum allowed"; OpenAI: "supports at most 16384 completion tokens"), or
    0 when it names none (send no max_tokens at all). None: a 400 about anything
    else, which must still raise."""
    text = str(exc).lower()
    if not any(name in text for name in ("max_tokens", "max_completion_tokens", "maximum output", "output tokens")):
        return None
    if "temperature" in text:
        return None
    text = re.sub(r"(error code|status(?: code)?)\W*\d+", " ", text)  # the HTTP status is not a limit
    below = [int(n) for n in re.findall(r"\d{3,7}", text) if asked and 256 <= int(n) < asked]
    return max(below) if below else 0


def _rejects_temperature(exc: Exception) -> bool:
    """Is this 400 the endpoint saying the model won't take our `temperature`?

    Matched on the message, because gateways word it differently (litellm:
    "does not support temperature=0. Only temperature=1 is supported"; the
    Anthropic API: "`temperature` may not be set ...") and a 400 about anything
    else must still raise."""
    text = str(exc).lower()
    return "temperature" in text and any(
        marker in text for marker in ("not support", "unsupported", "only temperature", "may not be set", "not allowed")
    )


def embed_text_ollama(model: str, text: str, host: str | None = None) -> list[float]:
    response = _ollama_embed_client(host).embed(model=model, input=text)
    return response.embeddings[0]


def describe_image_ollama(
    image: Path, model: str, prompt: str, timeout: int, host: str | None = None
) -> str:
    response = _ollama_client(timeout, host).chat(
        model=model,
        messages=[{"role": "user", "content": prompt, "images": [str(image)]}],
    )
    return (response.message.content or "").strip()


def describe_image_openrouter(
    image: Path, model: str, prompt: str, timeout: int, env: dict, max_retries: int | None = None
) -> str:
    client = _openrouter_client(env, timeout)
    if max_retries is not None:
        client = client.with_options(max_retries=max_retries)
    response = client.chat.completions.create(
        model=model,
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": _image_data_url(image)}},
                ],
            }
        ],
    )
    return _first_choice_content(response)
