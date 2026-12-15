"""Per-domain config (spec 2026-11-09 §5.3).

`<ARTMIND_HOME>/domains/plan/<domain>.yaml` is user data (never seeded). A parent
domain's file applies to a child without one (most specific wins, never merged).
This module reads what the CLI needs: the domain-name rule, the narrator, and the name
corrections and rejections the preprocess stage learns (spec 2026-12-05 §5.4). Other keys (written
for the planner removed in 0.13) are ignored.
"""
from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

import yaml

_DOMAIN_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]*(\.[A-Za-z0-9_][A-Za-z0-9_-]*)*")
_CLASS_RE = re.compile(r"[A-Z_][A-Z0-9_]*")


class DomainConfigError(ValueError):
    """A per-domain config file cannot be read or breaks the narrator shape."""


def is_domain_name(name) -> bool:
    """True for a dotted domain name whose whole string matches (no trailing newline, no path parts)."""
    return isinstance(name, str) and _DOMAIN_RE.fullmatch(name) is not None


def config_dir() -> Path:
    import paths

    return Path(paths.DOMAIN_PLAN_DIR)


def config_file(domain: str) -> Path | None:
    """The most specific file for `domain`: its own, else its nearest parent's."""
    if not is_domain_name(domain):
        return None
    parts = domain.split(".")
    for i in range(len(parts), 0, -1):
        path = config_dir() / f"{'.'.join(parts[:i])}.yaml"
        if path.is_file():
            return path
    return None


def _class_name(raw: str, source: str, what: str = "narrator entity_class") -> str:
    name = re.sub(r"[^A-Za-z0-9_]", "_", raw.strip()).upper()
    if not _CLASS_RE.fullmatch(name) or not re.search(r"[A-Z]", name):
        raise DomainConfigError(f"{source}: {what} {raw!r} is not a usable class name")
    return name


def narrator(domain: str) -> dict | None:
    """`{entity_class, name, aliases}` from the domain's config file, or None when no file or no
    narrator is configured. Raises DomainConfigError for an unreadable file or a malformed narrator.
    The domain vocabulary's narrator entry (spec 2026-12-10 §10.1) wins; the plan config is the
    fallback for vaults without one."""
    from artmind.vocabulary import model as vocabulary

    try:
        entry = vocabulary.load(domain).narrator() if is_domain_name(domain) else None
    except vocabulary.VocabularyError as exc:
        raise DomainConfigError(str(exc)) from exc
    if entry is not None:
        seen, aliases = {entry.name.casefold()}, []
        for alias in entry.aliases:
            if alias.casefold() not in seen:
                seen.add(alias.casefold())
                aliases.append(alias)
        return {"entity_class": _class_name(entry.entity_class, str(vocabulary.vocabulary_file(domain))),
                "name": entry.name, "aliases": aliases}
    return plan_narrator(domain)


def plan_narrator(domain: str) -> dict | None:
    """The narrator the plan config file names (`{entity_class, name, aliases}`), ignoring the
    vocabulary; None when there is none. Raises DomainConfigError for a malformed one."""
    path = config_file(domain)
    if path is None:
        return None
    data = _read(path)
    raw = data.get("narrator")
    if raw is None:
        return None
    if (not isinstance(raw, dict) or not {"entity_class", "name"} <= set(raw) <= {"entity_class", "name", "aliases"}
            or not all(isinstance(raw[k], str) and raw[k].strip() for k in raw if k != "aliases")):
        raise DomainConfigError(f"{path}: narrator must be {{entity_class, name, aliases?}} (strings; aliases a list)")
    aliases = raw.get("aliases", [])
    if not isinstance(aliases, list) or not all(isinstance(a, str) and a.strip() for a in aliases):
        raise DomainConfigError(f"{path}: narrator aliases must be a list of non-empty strings")
    seen, unique = set(), []
    for alias in (a.strip() for a in aliases):
        if alias.casefold() not in seen:
            seen.add(alias.casefold())
            unique.append(alias)
    return {"entity_class": _class_name(raw["entity_class"], str(path)), "name": raw["name"].strip(),
            "aliases": unique}


def _read(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise DomainConfigError(f"{path} cannot be read: {exc}") from exc
    return data if isinstance(data, dict) else {}


# ── learned name corrections (spec 2026-12-05 §5.4) ───────────────────────────


def _fold(text: str) -> str:
    return " ".join(str(text).split()).casefold()


def _parse_corrections(data: dict, source: str) -> tuple[dict[str, dict[str, str]], list[str]]:
    """`({CLASS: {heard: canonical}}, [rejected heard spellings])`, checked."""
    raw = data.get("name_corrections")
    corrections: dict[str, dict[str, str]] = {}
    if raw is not None:
        if not isinstance(raw, dict):
            raise DomainConfigError(f"{source}: name_corrections must be a map of CLASS: {{heard: name}}")
        for cls, pairs in raw.items():
            if not isinstance(cls, str):
                raise DomainConfigError(f"{source}: name_corrections class {cls!r} must be a string")
            name = _class_name(cls, source, "name_corrections class")
            if not isinstance(pairs, dict):
                raise DomainConfigError(f"{source}: name_corrections.{cls} must be a map of heard: name")
            bucket = corrections.setdefault(name, {})
            for heard, canonical in pairs.items():
                if not (isinstance(heard, str) and heard.strip() and isinstance(canonical, str) and canonical.strip()):
                    raise DomainConfigError(
                        f"{source}: name_corrections.{cls}: {heard!r}: {canonical!r} must be two non-empty strings")
                bucket[" ".join(heard.split())] = " ".join(canonical.split())
    rejections_raw = data.get("name_rejections")
    rejections: list[str] = []
    if rejections_raw is not None:
        if not isinstance(rejections_raw, list) or not all(isinstance(r, str) and r.strip() for r in rejections_raw):
            raise DomainConfigError(f"{source}: name_rejections must be a list of non-empty strings")
        for r in rejections_raw:
            if _fold(r) not in {_fold(x) for x in rejections}:
                rejections.append(" ".join(r.split()))
    check_corrections(corrections, rejections, source)
    return corrections, rejections


def check_corrections(corrections: dict[str, dict[str, str]], rejections: list[str], source: str) -> None:
    """One heard spelling maps to one name: refuse a heard spelling that is also a canonical name,
    one heard spelling mapped to two different names, and a spelling both approved and rejected.
    The message names the pair."""
    canonical = {_fold(n): n for pairs in corrections.values() for n in pairs.values()}
    seen: dict[str, tuple[str, str, str]] = {}
    for cls, pairs in corrections.items():
        for heard, name in pairs.items():
            key = _fold(heard)
            if key in canonical:
                raise DomainConfigError(
                    f"{source}: name_corrections: {heard!r} is both a heard spelling ({heard!r} -> {name!r}) "
                    f"and a canonical name ({canonical[key]!r})")
            if key in seen and _fold(seen[key][2]) != _fold(name):
                other_cls, other_heard, other_name = seen[key]
                raise DomainConfigError(
                    f"{source}: name_corrections: {heard!r} maps to {name!r} under {cls} and to "
                    f"{other_name!r} under {other_cls}; one heard spelling maps to one name")
            seen[key] = (cls, heard, name)
    for r in rejections:
        if _fold(r) in seen:
            raise DomainConfigError(
                f"{source}: {r!r} is in both name_rejections and name_corrections ({seen[_fold(r)][2]!r})")


def name_corrections(domain: str) -> dict[str, dict[str, str]]:
    """`{CLASS: {heard: canonical}}` from the domain's config file ({} when none)."""
    path = config_file(domain)
    if path is None:
        return {}
    return _parse_corrections(_read(path), str(path))[0]


def name_rejections(domain: str) -> list[str]:
    """Heard spellings a person rejected, so they are not proposed again ([] when none)."""
    path = config_file(domain)
    if path is None:
        return []
    return _parse_corrections(_read(path), str(path))[1]


def corrections_index(domain: str) -> dict[str, tuple[str, str]]:
    """`{heard (case-folded): (canonical, CLASS)}`, the shape `name_correction.apply_corrections` takes."""
    return {_fold(heard): (name, cls) for cls, pairs in name_corrections(domain).items()
            for heard, name in pairs.items()}


def write_target(domain: str) -> Path:
    """The file a correction for `domain` is written to: the one `config_file` reads (the
    domain's own, else its nearest parent's), else a new file of the domain's own."""
    if not is_domain_name(domain):
        raise DomainConfigError(f"{domain!r} is not a domain name")
    return config_file(domain) or config_dir() / f"{domain}.yaml"


def _write_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.stem}-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(yaml.safe_dump(data, sort_keys=False, allow_unicode=True))
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def write_name_correction(domain: str, heard: str, name: str, entity_class: str, *, dry_run: bool = False) -> dict:
    """Record `heard` -> `name` under `entity_class`. A rejection of `heard` is withdrawn. The
    whole file is re-validated before writing; every other key survives (YAML comments do not).
    Returns `{path, class, heard, name, replaced, unrejected, changed}`."""
    heard, name = " ".join(str(heard).split()), " ".join(str(name).split())
    if not heard or not name:
        raise DomainConfigError("a heard spelling and a name are both needed")
    path = write_target(domain)
    data = _read(path) if path.is_file() else {}
    corrections, rejections = _parse_corrections(data, str(path))
    cls = _class_name(entity_class, str(path), "class")
    bucket = corrections.setdefault(cls, {})
    previous_key = next((h for h in bucket if _fold(h) == _fold(heard)), None)
    replaced = bucket.get(previous_key) if previous_key else None
    if previous_key:
        del bucket[previous_key]
    bucket[heard] = name
    remaining = [r for r in rejections if _fold(r) != _fold(heard)]
    check_corrections(corrections, remaining, str(path))
    result = {"path": str(path), "class": cls, "heard": heard, "name": name, "replaced": replaced,
              "unrejected": len(remaining) != len(rejections), "changed": replaced != name or len(remaining) != len(rejections)}
    if dry_run or not result["changed"]:
        return result
    data["name_corrections"] = corrections
    if remaining:
        data["name_rejections"] = remaining
    else:
        data.pop("name_rejections", None)
    _write_atomic(path, data)
    return result


def write_name_rejection(domain: str, heard: str, *, dry_run: bool = False) -> dict:
    """Remember that `heard` is not a mis-hearing, so it is not proposed again. Refused while the
    spelling is an approved correction. Returns `{path, heard, changed}`."""
    heard = " ".join(str(heard).split())
    if not heard:
        raise DomainConfigError("a heard spelling is needed")
    path = write_target(domain)
    data = _read(path) if path.is_file() else {}
    corrections, rejections = _parse_corrections(data, str(path))
    changed = _fold(heard) not in {_fold(r) for r in rejections}
    rejections = rejections + [heard] if changed else rejections
    check_corrections(corrections, rejections, str(path))
    result = {"path": str(path), "heard": heard, "changed": changed}
    if dry_run or not changed:
        return result
    data["name_rejections"] = rejections
    _write_atomic(path, data)
    return result
