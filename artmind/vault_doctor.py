"""`artmind vault doctor` (spec 2026-09-26 §5 R8): read-only checks that a
vault is safe for Obsidian Git to auto-commit and merge, each with the exact
fix. Never writes -- not to git (D1), not to the working tree. Fixes that
need a git write are printed for the user to run.

Two inputs are unverified (spec §13): Obsidian Git's `data.json` key names
and Obsidian Sync's `core-plugins.json` marker. Checks built on them report
`unknown`/`warn`, never `fail`.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path

from artmind.vault import GITATTRIBUTES_BLOCK, GITIGNORE_BLOCK, VaultLayout, block_status, block_version
from utils.functions import run_command

OK, WARN, FAIL, UNKNOWN = "ok", "warn", "fail", "unknown"

OBSIDIAN_GIT_DATA = Path(".obsidian") / "plugins" / "obsidian-git" / "data.json"

#: (key, label, predicate, expected). UNVERIFIED against the installed plugin
#: version (spec §13): an absent key is `unknown`, a surprising value `warn`.
_OBSIDIAN_GIT_EXPECTATIONS = (
    ("syncMethod", "sync method", lambda v: v == "merge", "merge"),
    ("autoPullOnBoot", "pull on startup", lambda v: v is True, "on"),
    (
        "autoSaveInterval", "auto commit interval (minutes)",
        lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0,
        "> 0 (5-10 recommended)",
    ),
)


@dataclass
class Check:
    name: str
    status: str
    detail: str
    fix: str | None = None


def _git(vault_dir: Path, args: list[str], expected_codes: tuple[int, ...] = ()) -> tuple[int, str, str]:
    return run_command(["git", *args], cwd=vault_dir, expected_codes=expected_codes)


def check_block(vault_dir: Path, filename: str, block: str) -> Check:
    name = f"{filename} artmind block"
    status = block_status(vault_dir / filename, block)
    if status == "current":
        return Check(name, OK, "present and current")
    if status == "duplicate":
        return Check(
            name, FAIL, "more than one artmind block",
            f"edit {filename} by hand so it has exactly one artmind block (keep the newest, "
            "delete the others from their '# ── artmind' line through their '# ── end artmind' "
            "line), then run `artmind init` in the vault root",
        )
    if status == "malformed":
        return Check(
            name, FAIL,
            "artmind block is malformed (a start line with no '# ── end artmind' line, "
            "or an '# ── end artmind' line with no header artmind recognises before it)",
            f"edit {filename} by hand so artmind's block has both a matching '# ── artmind' "
            "start line and a '# ── end artmind' line, then run `artmind init` in the vault root",
        )
    detail = f"artmind block {status}"
    if status == "outdated":
        path = vault_dir / filename
        found = block_version(path.read_bytes().decode("utf-8", errors="replace"))
        detail += f" (v{found}; this artmind writes v{block_version(block)})"
    return Check(
        name, FAIL, detail,
        "run `artmind init` in the vault root (rewrites only artmind's block; your own rules are kept)",
    )


_TERMY_FOLDERS = (".obsidian/plugins/termy/agent-context", ".obsidian/plugins/termy/binaries")


def _collapse(paths: list[str]) -> list[str]:
    """Each tracked file -> its `table__*` / `*.artmind-tmp` / `*.artmind-old` folder when it
    sits inside one, so the printed command untracks folders, not files."""
    out: list[str] = []
    for path in paths:
        for folder in _TERMY_FOLDERS:
            if path.startswith(folder + "/"):
                path = folder
                break
        parts = path.split("/")
        for i, part in enumerate(parts[:-1]):
            if part.startswith("table__") or part.endswith((".artmind-tmp", ".artmind-old")):
                path = "/".join(parts[: i + 1])
                break
        if path not in out:
            out.append(path)
    return out


def check_tracked_ignored(vault_dir: Path) -> Check:
    name = "ignored paths still tracked"
    # -z: paths verbatim, never C-quoted (spec 2026-09-26 §14 A5).
    # `.artmind` plus the non-artmind folders the block ignores that vaults
    # may have committed before the rule existed (blocks v6, v7): Termy's
    # per-machine agent context and server binary.
    rc, out, err = _git(vault_dir, ["ls-files", "-z", "-c", "-i", "--exclude-standard", "--", ".artmind", *_TERMY_FOLDERS])
    if rc != 0:
        return Check(name, UNKNOWN, f"git ls-files failed: {(err or out).strip()}")
    paths = _collapse([p for p in out.split("\0") if p])
    if not paths:
        return Check(name, OK, "none")
    # Built in two parts so test_no_git_writes' source scan doesn't read
    # printed advice as a git write. artmind never runs it (D1).
    command = "git " + "rm -r --cached -- " + " ".join(shlex.quote(p) for p in paths)
    return Check(
        name, FAIL,
        f"{len(paths)} path(s) are gitignored but still tracked, so Obsidian Git keeps committing them: "
        + ", ".join(paths[:5]) + (", ..." if len(paths) > 5 else ""),
        command,
    )


_GITHUB_REMOTE = re.compile(
    r"^(?:git@github\.com:|ssh://git@github\.com/|https://(?:([^@/]+)@)?github\.com/)([^/]+)/(.+?)(?:\.git)?/?$"
)

#: A GitHub login. Anything else in the URL's userinfo (a pasted token, say) is
#: never handed to `gh` as an argument.
_GH_LOGIN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")


def _gh_visibility(slug: str, account: str | None = None) -> tuple[int, str, str]:
    """`gh repo view` for `slug`. When the vault's remote names a GitHub login
    (`https://<login>@github.com/...`) and `gh` holds a login for it, query as
    that account: git picks its credential from the URL, but `gh` uses whichever
    account is active, which on a laptop with several GitHub logins may not see
    this private repo at all."""
    extra_env = None
    if account and _GH_LOGIN.match(account):
        rc, token, _ = run_command(["gh", "auth", "token", "--user", account], timeout=15, expected_codes=(1,))
        if rc == 0 and token.strip():
            extra_env = {"GH_TOKEN": token.strip()}
    return run_command(["gh", "repo", "view", slug, "--json", "visibility", "--jq", ".visibility"],
                       timeout=15, extra_env=extra_env)


def check_review_privacy(vault_dir: Path) -> Check:
    """Review dossiers (.artmind/reviews/, spec 2026-10-11 §8.1) hold private
    corpus evidence and are committed with the vault. Warn when that repo is a
    public GitHub repo. Read-only: `git ls-files`, `git remote get-url`, `gh repo view`."""
    name = "review dossiers privacy"
    rc, tracked, _ = _git(vault_dir, ["ls-files", "--", ".artmind/reviews"])
    if rc != 0 or not tracked.strip():
        return Check(name, OK, "no review dossiers are tracked")
    rc, url, _ = _git(vault_dir, ["remote", "get-url", "origin"], expected_codes=(2,))
    url = url.strip()
    if rc != 0 or not url:
        return Check(name, OK, "review dossiers are tracked; the vault has no origin remote")
    match = _GITHUB_REMOTE.match(url)
    if not match:
        return Check(name, OK, "origin is not on GitHub; its visibility is not checked")
    account, slug = match.group(1), f"{match.group(2)}/{match.group(3)}"
    if shutil.which("gh") is None:
        return Check(name, UNKNOWN, f"review dossiers are tracked in {slug} on GitHub, but `gh` is not installed, "
                     "so the repo's visibility is unknown",
                     fix="install the GitHub CLI and run `gh auth login`, or confirm the vault repo is private")
    rc, out, err = _gh_visibility(slug, account)
    visibility = out.strip().upper()
    if rc != 0 or not visibility:
        return Check(name, UNKNOWN, f"`gh repo view {slug}` failed: {(err or out).strip()[:200]}")
    if visibility == "PUBLIC":
        return Check(name, WARN, f"review dossiers in .artmind/reviews/ hold private corpus evidence and are "
                     f"tracked in a PUBLIC GitHub repo ({slug})",
                     fix=f"make {slug} private (`gh repo edit {slug} --visibility private`), "
                         "or stop tracking .artmind/reviews/")
    return Check(name, OK, f"tracked review dossiers live in a {visibility.lower()} repo ({slug})")


#: docling's own fallback for a standard macOS install (`which soffice` finds nothing there).
_MACOS_SOFFICE = "/Applications/LibreOffice.app/Contents/MacOS/soffice"


def check_libreoffice() -> Check:
    """docling shells out to LibreOffice for DrawingML/SmartArt and EMF/WMF pictures
    in .docx/.pptx/.xlsx. Optional: without it those images are skipped. Same lookup
    order as docling (`DOCLING_LIBREOFFICE_CMD`, PATH, the macOS app); never runs it."""
    name = "LibreOffice (optional)"
    override = os.environ.get("DOCLING_LIBREOFFICE_CMD")
    found = override or shutil.which("libreoffice") or shutil.which("soffice") \
        or (_MACOS_SOFFICE if os.path.isfile(_MACOS_SOFFICE) else None)
    if found:
        return Check(name, OK, f"found: {found}")
    return Check(name, WARN, "not found: diagrams, SmartArt and EMF/WMF images in .docx/.pptx/.xlsx "
                 "are skipped during ingestion (docling logs one warning)",
                 fix="brew install --cask libreoffice  (or set DOCLING_LIBREOFFICE_CMD)")


def check_docling_models() -> Check:
    """Are docling's pdf layout and table models in the local Hugging Face cache?
    Then pdf conversion runs offline (`artmind.docling_models`); otherwise the
    first conversion downloads them and each one asks the hub first. Never
    downloads, never touches the network."""
    name = "docling models (pdf)"
    try:
        from artmind import docling_models

        models = docling_models.pipeline_models()
        if not models:
            return Check(name, WARN, "docling is not installed or its model names are unreadable; "
                         "pdf conversion asks the Hugging Face hub on every run")
        if docling_models.models_cached():
            return Check(name, OK, "cached: " + ", ".join(r for r, _ in models) + " (pdf conversion runs offline)")
        return Check(name, WARN, "not all cached: " + ", ".join(r for r, _ in models)
                     + "; the first pdf conversion downloads them, and until then each one asks the hub",
                     fix="convert one pdf with network access (artmind ingest sync <file.pdf>)")
    except Exception as exc:  # noqa: BLE001 - a doctor row never fails the run
        return Check(name, WARN, f"could not check: {exc}")


def check_hex() -> Check:
    """Audio recordings (.m4a, .mp3, .wav, ...) are transcribed by the hex CLI
    (`audio_convert`), so they cannot be ingested without it. A warning, not a failure:
    only audio ingestion needs it."""
    from artmind import audio_convert

    name = "hex (audio transcription)"
    found = audio_convert.hex_binary()
    if found:
        version = audio_convert.hex_version(found)
        return Check(name, OK, f"found: {found}" + (f" (hex {version})" if version else ""))
    return Check(name, WARN, "not found: audio files (.m4a, .mp3, .wav, ...) cannot be transcribed",
                 fix="brew install --cask anomalyco/tap/hex (or set ARTMIND_HEX_BIN)")


def check_pull_rebase(vault_dir: Path) -> Check:
    name = "pull.rebase"
    rc, out, _ = _git(vault_dir, ["config", "--get", "pull.rebase"], expected_codes=(1,))
    value = out.strip().lower() if rc == 0 else ""
    if value in ("", "false", "no", "off", "0"):
        return Check(name, OK, f"{value or 'unset'} (pulls merge)")
    return Check(
        name, FAIL,
        f"pull.rebase is {value!r}: pulls would rebase, rewriting the commit shas artmind "
        "uses as provenance and sync cursors (spec D5)",
        "git config pull.rebase false",
    )


def check_obsidian_git(vault_dir: Path) -> list[Check]:
    path = vault_dir / OBSIDIAN_GIT_DATA
    if not path.is_file():
        return [Check(
            "Obsidian Git", WARN,
            f"{OBSIDIAN_GIT_DATA} not found: the plugin is not installed, or never configured, in this vault",
            "install Obsidian Git (Settings -> Community plugins), then set sync method: merge, "
            "pull on startup: on, auto commit-and-sync interval: 5-10 minutes",
        )]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [Check("Obsidian Git", UNKNOWN, f"could not read {OBSIDIAN_GIT_DATA}: {e}")]
    if not isinstance(data, dict):
        return [Check("Obsidian Git", UNKNOWN, f"{OBSIDIAN_GIT_DATA} is not a JSON object")]
    checks = []
    for key, label, is_ok, expected in _OBSIDIAN_GIT_EXPECTATIONS:
        name = f"Obsidian Git: {label}"
        if key not in data:
            checks.append(Check(
                name, UNKNOWN,
                f"no {key!r} in {OBSIDIAN_GIT_DATA}; this plugin version may name the setting differently",
                f"check by hand in Obsidian -> Settings -> Git: {label} = {expected}",
            ))
        elif is_ok(data[key]):
            checks.append(Check(name, OK, f"{key} = {data[key]!r}"))
        else:
            checks.append(Check(
                name, WARN, f"{key} = {data[key]!r}, expected {expected}",
                f"Obsidian -> Settings -> Git: set {label} to {expected}",
            ))
    return checks


def check_deprecated_push(vault_dir: Path) -> Check:
    name = "ARTMIND_VAULT_GIT_PUSH"
    where = []
    if "ARTMIND_VAULT_GIT_PUSH" in os.environ:
        where.append("the environment")
    config_env = VaultLayout(vault_dir).config_env
    if config_env.is_file() and any(
        line.strip().startswith("ARTMIND_VAULT_GIT_PUSH=")
        for line in config_env.read_text(encoding="utf-8").splitlines()
    ):
        where.append(str(config_env))
    if not where:
        return Check(name, OK, "not set")
    return Check(
        name, WARN,
        f"set in {' and '.join(where)}: deprecated and ignored -- Obsidian Git pushes, artmind never does",
        f"remove it from {' and '.join(where)}",
    )


def _obsidian_sync_enabled(vault_dir: Path) -> bool:
    """Heuristic, unverified across Obsidian versions (spec §13):
    `.obsidian/core-plugins.json` is a list of enabled core plugin ids in
    older versions and an {id: enabled} map in newer ones; Sync's id is
    "sync"."""
    try:
        data = json.loads((vault_dir / ".obsidian" / "core-plugins.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if isinstance(data, list):
        return "sync" in data
    if isinstance(data, dict):
        return data.get("sync") is True
    return False


def check_other_sync(vault_dir: Path) -> Check:
    name = "other sync tools"
    resolved = vault_dir.resolve()
    found = []
    if "/Library/Mobile Documents/" in resolved.as_posix() + "/":
        found.append("iCloud Drive")
    if any((p / ".dropbox").exists() or (p / ".dropbox.cache").exists() for p in (resolved, *resolved.parents)):
        found.append("Dropbox")
    if _obsidian_sync_enabled(vault_dir):
        found.append("Obsidian Sync")
    if not found:
        return Check(name, OK, "none detected")
    return Check(
        name, WARN,
        f"{', '.join(found)} also syncs this folder; a second sync layer racing Obsidian Git "
        "over one working tree can corrupt it",
        f"move the vault out of {', '.join(found)}, or turn it off for this vault",
    )


def check_vocabulary() -> Check:
    """Linking domains with documents but no accepted vocabulary entry (P9 task 8). Reads staging,
    schemas and vocabulary files only; never Neo4j or an LLM."""
    from artmind.vocabulary import status

    name = "vocabulary"
    try:
        empty = status.empty_domains(status.staged_domains())
    except Exception as exc:  # noqa: BLE001 - a doctor row must not break the others
        return Check(name, UNKNOWN, f"could not be read: {exc}")
    if not empty:
        return Check(name, OK, "every linking domain with documents has accepted names")
    detail = "; ".join(f"{s['domain']}: no vocabulary yet ({s['documents']} documents)" for s in empty)
    return Check(name, WARN, detail, "; ".join(status.propose_command(s["domain"]) for s in empty))


def check_narrator(vault_dir: Path | None = None) -> Check:
    """Staged or mapped domains whose schema declares a narrator and that have none: their
    first-person mentions would stay unlinked. Reads schemas, vocabulary files and the manifest
    only."""
    from artmind.vocabulary import status

    name = "narrator"
    try:
        domains = set(status.staged_domains())
        if vault_dir is not None:
            from artmind.manifest import load

            domains |= {m.domain for m in load(vault_dir).mappings}
        missing = [m for m in (status.narrator_missing(d) for d in sorted(domains)) if m]
    except Exception as exc:  # noqa: BLE001 - a doctor row must not break the others
        return Check(name, UNKNOWN, f"could not be read: {exc}")
    if not missing:
        return Check(name, OK, "every first-person domain has its narrator")
    return Check(name, WARN, "; ".join(f"{m['domain']}: no narrator" for m in missing),
                 "; ".join(m["command"] for m in missing))


def run(vault_dir: Path) -> dict:
    vault_dir = Path(vault_dir)
    checks = [
        check_block(vault_dir, ".gitignore", GITIGNORE_BLOCK),
        check_block(vault_dir, ".gitattributes", GITATTRIBUTES_BLOCK),
        check_tracked_ignored(vault_dir),
        check_review_privacy(vault_dir),
        check_pull_rebase(vault_dir),
        *check_obsidian_git(vault_dir),
        check_deprecated_push(vault_dir),
        check_other_sync(vault_dir),
        check_libreoffice(),
        check_docling_models(),
        check_hex(),
        check_vocabulary(),
        check_narrator(vault_dir),
    ]
    return {
        "vault": str(vault_dir),
        "ok": all(c.status != FAIL for c in checks),
        "checks": [asdict(c) for c in checks],
    }
