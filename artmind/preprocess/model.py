"""The recipe format (spec 2026-12-05 §4.2): `preprocess.yaml` plus one prompt file per LLM step.

Version guard (plan amendment A1): `preprocess save` refuses a changed recipe without a `version`
bump, and a downgrade, against the saved copy (the saved-view rule), and stamps
`saved: {version, fingerprint}` into the stored `preprocess.yaml`; loading refuses a stored recipe
edited in place without a bump (the topic-plan rule, `topics/plan.check_version`).
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]*")
STEP_ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]*")
PROMPT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\.md")
SOURCE_TYPE_RE = re.compile(r"[a-z0-9]+")
AUDIO_GROUP = "audio"
KINDS = ("names", "llm")
RESERVED_KINDS = ("code",)
MODES = ("per_paragraph", "whole")
CHECK_KEYS = ("max_shrink", "keep_numbers", "keep_capitalised")
TOP_KEYS = ("name", "version", "description", "applies_to", "steps", "saved")
STEP_KEYS = {"names": {"id", "kind", "names"}, "llm": {"id", "kind", "mode", "prompt", "check"}}


class RecipeError(ValueError):
    """A recipe that cannot be loaded, saved or bound."""


@dataclass(frozen=True)
class StepSpec:
    id: str
    kind: str
    mode: str | None = None
    prompt: str | None = None
    check: dict = field(default_factory=dict)
    names: tuple[str, ...] = ()


@dataclass(frozen=True)
class RecipeSpec:
    name: str
    version: int
    description: str
    applies_to: tuple[str, ...]
    steps: tuple[StepSpec, ...]
    saved: dict | None = None
    raw: dict = field(default_factory=dict, compare=False, repr=False)

    def definition(self) -> dict:
        """What the fingerprint covers: the parsed file without its `saved` stamp."""
        return {k: v for k, v in self.raw.items() if k != "saved"}

    def prompt_files(self) -> list[str]:
        return sorted({s.prompt for s in self.steps if s.prompt})


def _need(ok: bool, msg: str) -> None:
    if not ok:
        raise RecipeError(msg)


def expand_applies_to(applies_to) -> set[str]:
    """Source types as `source_type` records them (suffix without the dot): `audio` stands for
    every suffix in `audio_convert.AUDIO_SUFFIXES`."""
    from artmind.audio_convert import AUDIO_SUFFIXES

    out: set[str] = set()
    for t in applies_to:
        if t == AUDIO_GROUP:
            out |= {s.lstrip(".") for s in AUDIO_SUFFIXES}
        else:
            out.add(t)
    return out


def _parse_step(raw, i: int, seen: set[str]) -> StepSpec:
    where = f"steps[{i}]"
    _need(isinstance(raw, dict), f"{where} must be a map")
    sid = raw.get("id")
    _need(isinstance(sid, str) and STEP_ID_RE.fullmatch(sid) is not None,
          f"{where}.id must be lowercase letters, digits, '_' or '-'")
    _need(sid not in seen, f"step id {sid!r} is used twice")
    seen.add(sid)
    kind = raw.get("kind")
    _need(kind not in RESERVED_KINDS, f"step {sid!r}: kind {kind!r} is reserved and not built yet")
    _need(kind in KINDS, f"step {sid!r}: kind must be one of {list(KINDS)}, not {kind!r}")
    unknown = sorted(set(raw) - STEP_KEYS[kind])
    _need(not unknown, f"step {sid!r}: unknown key(s) {unknown} for kind {kind!r}")
    if kind == "names":
        names = raw.get("names", [])
        _need(isinstance(names, list) and all(isinstance(n, str) and n.strip() for n in names),
              f"step {sid!r}: names must be a list of non-empty strings")
        return StepSpec(id=sid, kind=kind, names=tuple(n.strip() for n in names))
    mode = raw.get("mode")
    _need(mode in MODES, f"step {sid!r}: mode must be one of {list(MODES)}, not {mode!r}")
    prompt = raw.get("prompt")
    _need(isinstance(prompt, str) and PROMPT_RE.fullmatch(prompt) is not None,
          f"step {sid!r}: prompt must be a .md file name in the recipe folder, not {prompt!r}")
    check = raw.get("check") or {}
    _need(isinstance(check, dict), f"step {sid!r}: check must be a map")
    bad = sorted(set(check) - set(CHECK_KEYS))
    _need(not bad, f"step {sid!r}: unknown check key(s) {bad}; expected {list(CHECK_KEYS)}")
    if "max_shrink" in check:
        v = check["max_shrink"]
        _need(isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v < 1,
              f"step {sid!r}: check.max_shrink must be a number between 0 and 1")
    for key in ("keep_numbers", "keep_capitalised"):
        _need(key not in check or isinstance(check[key], bool), f"step {sid!r}: check.{key} must be true or false")
    return StepSpec(id=sid, kind=kind, mode=mode, prompt=prompt, check=dict(check))


def parse_recipe(data, folder_name: str) -> RecipeSpec:
    _need(isinstance(data, dict), "preprocess.yaml must be a map")
    unknown = sorted(set(data) - set(TOP_KEYS))
    _need(not unknown, f"preprocess.yaml: unknown key(s) {unknown}")
    missing = [k for k in ("name", "version", "applies_to", "steps") if k not in data]
    _need(not missing, f"preprocess.yaml is missing {missing}")
    name = data["name"]
    _need(isinstance(name, str) and NAME_RE.fullmatch(name) is not None,
          f"name {name!r} must be lowercase letters, digits and hyphens")
    _need(name == folder_name, f"name {name!r} must equal its folder name {folder_name!r}")
    version = data["version"]
    _need(isinstance(version, int) and not isinstance(version, bool) and version > 0,
          "version must be a positive integer")
    description = data.get("description", "")
    _need(isinstance(description, str), "description must be a string")
    applies = data["applies_to"]
    _need(isinstance(applies, list) and applies, "applies_to must be a non-empty list of source types")
    for t in applies:
        _need(isinstance(t, str) and SOURCE_TYPE_RE.fullmatch(t) is not None,
              f"applies_to: {t!r} must be `audio` or a lowercase file suffix without the dot (m4a, pdf)")
    steps_raw = data["steps"]
    _need(isinstance(steps_raw, list) and steps_raw, "steps must be a non-empty list")
    seen: set[str] = set()
    steps = tuple(_parse_step(s, i, seen) for i, s in enumerate(steps_raw))
    saved = data.get("saved")
    _need(saved is None or isinstance(saved, dict), "saved must be a map (written by `preprocess save`)")
    return RecipeSpec(name=name, version=version, description=description.strip(),
                      applies_to=tuple(applies), steps=steps, saved=saved, raw=dict(data))


def fingerprint(spec: RecipeSpec, prompts: dict[str, bytes]) -> str:
    """Hash of the definition (without `saved`) and every prompt file's name and bytes."""
    h = hashlib.sha256(json.dumps(spec.definition(), sort_keys=True, ensure_ascii=False, default=str).encode())
    for name in sorted(prompts):
        h.update(b"\0" + name.encode() + b"\0" + prompts[name])
    return h.hexdigest()[:16]


def check_version(spec: RecipeSpec, prompts: dict[str, bytes]) -> None:
    """Refuse a stored recipe changed in place without a `version` bump, or downgraded below
    the version it was saved at. A recipe with no `saved` stamp has nothing to compare."""
    saved = spec.saved or {}
    saved_version, saved_fp = saved.get("version"), saved.get("fingerprint")
    if not isinstance(saved_version, int):
        return
    if spec.version < saved_version:
        raise RecipeError(f"recipe {spec.name!r}: version {spec.version} is below the saved version "
                          f"{saved_version} (a downgrade); restore `version: {saved_version}` or higher")
    if spec.version == saved_version and saved_fp and fingerprint(spec, prompts) != saved_fp:
        raise RecipeError(f"recipe {spec.name!r} changed (preprocess.yaml or a prompt file) but version "
                          f"{spec.version} was not bumped; set `version: {spec.version + 1}`")
