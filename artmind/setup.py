import shutil
import subprocess
from pathlib import Path

import yaml

from artmind.db import _init_db
from artmind.graph_query import neo4j_session
from artmind.schema_validate import validate_all_or_raise
from artmind.vault import VaultLayout, resolve_vault, write_gitattributes, write_gitignore
from paths import (
    ARTMIND_DATA_DIR,
    ARTMIND_HOME,
    DOMAIN_META_PATH,
    DOMAIN_SCHEMAS_DIR,
    GRAPH_SNAPSHOT_DIR,
    JOBS_DIR,
    KG_DIR,
    LOGS_DIR,
    MACHINE_CONFIG_DIR,
    MACHINE_CONFIG_ENV,
    MARKDOWNS_DIR,
    ORIGINALS_DIR,
    PACKAGE_ENV_EXAMPLE,
    PACKAGE_META_YAML,
    PACKAGE_OBSIDIAN_PLUGIN_DIR,
    PACKAGE_OPENCODE_DIR,
    PACKAGE_SCHEMAS_DIR,
    PACKAGE_SKILLS_DIR,
    REFINE_DIR,
    STRUCTURED_DIR,
    STRUCTURED_SNAPSHOT_DIR,
)
from utils.functions import load_env


#: A skill whose SKILL.md frontmatter says `audience: project` is for a project
#: folder's own agent (`artmind-search`), delivered by `artmind skills install`:
#: never copied into a run folder nor linked into a vault.
PROJECT_AUDIENCE = "project"


def skill_audience(skill_dir: Path) -> str | None:
    """The `audience` in a skill's SKILL.md frontmatter, or None."""
    try:
        text = (Path(skill_dir) / "SKILL.md").read_text(encoding="utf-8")
    except OSError:
        return None
    if not text.startswith("---"):
        return None
    end = text.find("\n---", 3)
    if end < 0:
        return None
    try:
        front = yaml.safe_load(text[3:end]) or {}
    except yaml.YAMLError:
        return None
    value = front.get("audience") if isinstance(front, dict) else None
    return value if isinstance(value, str) else None


def _packaged_skills() -> list[Path]:
    if not PACKAGE_SKILLS_DIR.is_dir():
        return []
    return [s for s in sorted(PACKAGE_SKILLS_DIR.iterdir()) if s.is_dir()]


def _vault_skills() -> list[Path]:
    """The packaged skills a run folder or vault agent gets (not `audience: project`)."""
    return [s for s in _packaged_skills() if skill_audience(s) != PROJECT_AUDIENCE]


def _project_skill_names() -> frozenset[str]:
    return frozenset(s.name for s in _packaged_skills() if skill_audience(s) == PROJECT_AUDIENCE)


def _seed_tree(src, dest, *, overwrite: bool = False, skip=frozenset()) -> int:
    """Copy each top-level entry of ``src`` into ``dest``. Returns entries written.

    Two policies, by what the tree holds:

    - ``overwrite=False`` — *user data* (``.env`` only). Existing entries are
      skipped so local edits survive re-running init.
    - ``overwrite=True`` — *package assets* (skills, opencode persona, domain
      schemas). These are shipped alongside the code with the package as their
      source of truth, so a reinstall must replace whatever the run folder
      holds; skipping them would freeze them at whatever version first seeded
      the run folder, and edits made in ``artmind/skills/`` or
      ``artmind/domains/schemas/`` would silently never reach the chat agent
      or the CLI.

    Entries are replaced wholesale, not merged, so a file deleted from a skill
    also disappears from the run folder. Names the package does not ship are left
    alone either way, so a domain added via `artmind domains add` (never
    committed to the package) is never pruned — but renaming or removing a
    schema in the package leaves its old run-folder copy in place too, since
    that name simply no longer appears in `src.iterdir()`.
    """
    if not src.is_dir():
        return 0
    dest.mkdir(parents=True, exist_ok=True)
    written = 0
    for entry in src.iterdir():
        if entry.name == ".DS_Store" or entry.name in skip:
            continue
        target = dest / entry.name
        if target.exists():
            if not overwrite:
                continue
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            else:
                target.unlink()
        if entry.is_dir():
            shutil.copytree(entry, target)
        else:
            shutil.copy2(entry, target)
        written += 1
    return written


# Keys that belong to a VAULT's own config.env (Neo4j connection, and the
# legacy path/location overrides the vault model now derives from the vault
# itself), not the machine-wide one. Mirrors docs/vault.md's "Machine-level
# config" table. Matched by literal line-start, same as the manual
# `grep -vE` fix docs/vault.md documented before this was automated (a
# commented-out `# ARTMIND_DATA_DIR=...` line is deliberately left alone).
#
# `artmind/env.example` itself no longer carries any of these -- it is
# machine-scoped by construction now, so this filter is a no-op on the
# "seeded fresh" path below. It still earns its keep on the "migrate an
# older install's legacy .env" path, where that file predates the split and
# genuinely does mix both scopes together.
_VAULT_SCOPED_ENV_PREFIXES = (
    "ARTMIND_KG_NEO4J_",
    "ARTMIND_DATA_DIR",
    "ARTMIND_VAULT_DIR",
    "ARTMIND_ARCHIVE_DIR",
)


def ensure_machine_config() -> dict:
    """Make sure ``~/.artmind/config.env`` -- the file every vault's
    machine-wide identity (LLM provider, API keys, embedding model) actually
    loads from (``paths.MACHINE_CONFIG_ENV``) -- exists and holds something.

    Deliberately keyed on ``paths.MACHINE_CONFIG_DIR`` (``Path.home() /
    ".artmind"``), NOT ``ARTMIND_HOME`` -- machine identity is the one thing
    shared by every vault on this machine, so this is safe and correct to call
    unconditionally, whether or not the caller happens to be vault-resident
    right now.

    Called from both ``scaffold_run_folder`` (``just dev-install`` /
    ``artmind setup``) and ``scaffold_vault`` (``artmind init``), so whichever
    of the two runs first is the one that actually creates it. Idempotent and
    never destructive -- three cases, in priority order:

    1. ``~/.artmind/config.env`` already exists -> left alone, action "ok".
    2. it's missing, but the legacy ``~/.artmind/.env`` (seeded by an older
       ``artmind9`` on this machine) holds real settings -> migrate them,
       stripping the vault-scoped keys above (their home is now a vault's own
       ``config.env``), action "migrated". Checked first so a returning
       user's actual settings always win over the bare template below.
    3. neither exists (a genuinely fresh machine) -> seed fresh from the
       package's ``env.example`` template, action "seeded" -- this is what
       makes a bare ``just dev-install`` produce a working, if default-filled,
       ``~/.artmind/config.env`` with no further step required.
    """
    if MACHINE_CONFIG_ENV.exists():
        return {"action": "ok", "path": str(MACHINE_CONFIG_ENV)}

    legacy_env = MACHINE_CONFIG_DIR / ".env"
    if legacy_env.is_file():
        source, action = legacy_env, "migrated"
    elif PACKAGE_ENV_EXAMPLE.is_file():
        source, action = PACKAGE_ENV_EXAMPLE, "seeded"
    else:
        return {"action": "missing", "path": str(MACHINE_CONFIG_ENV)}

    MACHINE_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    filtered = "".join(
        line for line in source.read_text(encoding="utf-8").splitlines(keepends=True)
        if not line.startswith(_VAULT_SCOPED_ENV_PREFIXES)
    )
    MACHINE_CONFIG_ENV.write_text(filtered, encoding="utf-8")
    MACHINE_CONFIG_ENV.chmod(0o600)
    return {"action": action, "path": str(MACHINE_CONFIG_ENV), "source": str(source)}


def ensure_vault_registry() -> dict:
    """Make sure the machine vault registry (`~/.artmind/vaults.yaml`) exists (registry
    spec R1). Never touches an existing file's entries. Called by `artmind setup`."""
    from artmind import vault_registry

    created = vault_registry.ensure_file()
    return {"action": "created" if created else "ok", "path": str(vault_registry.registry_file())}


def scaffold_run_folder() -> dict:
    """Create the run folder + data dirs and seed machine config, skills and schemas.

    Pure filesystem work — needs no Neo4j/config, so it is safe to run right
    after install, before the user has filled in ``~/.artmind/config.env``.

    Idempotent, but not inert: package assets (skills, opencode, domain schemas)
    are refreshed from the package on every run, while user data
    (``~/.artmind/config.env``, via ``ensure_machine_config``) is only seeded
    when absent. See ``_seed_tree``.

    Inside a vault (``ARTMIND_HOME`` is a vault's own ``.artmind/``) domain
    schemas and ``meta.yaml`` are NOT package assets but the user's committed
    files, so they are seeded only when absent -- the same rule, and the same
    helper (``_seed_vault_domains``), as ``scaffold_vault``. Overwriting them
    here let ``artmind setup`` run inside a vault silently replace every vault
    schema the package also ships a same-named copy of, plus ``meta.yaml``.

    The ``.claude/skills/`` and ``.opencode/`` seeds are skipped when
    ``ARTMIND_HOME`` is a *vault's* own ``.artmind/`` (i.e. this process is
    running inside a vault, not the machine home) — both have the same reason,
    not just belt-and-braces caution. Machine config is NOT gated this way:
    ``ensure_machine_config`` targets ``Path.home()`` directly regardless of
    ``ARTMIND_HOME``, so it is correct to call from inside a vault too (see its
    own docstring).

    - ``.claude/skills/`` and ``.opencode/agent/`` both live one level ABOVE
      ``ARTMIND_HOME`` when it is a vault's ``.artmind/`` — at
      ``<vault>/.claude/skills/`` and ``<vault>/.opencode/agent/``
      (``VaultLayout.skills_dir``/``opencode_agents_dir``, symlinked by
      ``scaffold_vault``/``init``, same as ``ARTMIND_AGENT_CWD`` in
      ``paths.py``), NOT ``<vault>/.artmind/.claude/skills/`` or
      ``<vault>/.artmind/.opencode/``, which is where this function would
      otherwise put them (``ARTMIND_HOME`` being the vault's ``.artmind/``).
      Seeding here would create a second, un-symlinked copy at the wrong path
      — one the vault's ``.gitignore`` (``.claude/skills/artmind-*`` and
      ``.opencode/agent/artmind*.md``, both written relative to the vault
      root) does not match, so it would get committed as vault content though
      it is a reproducible package asset. And a session run with cwd at that
      wrong path would never find either — see ``ARTMIND_AGENT_CWD``.

    See ``docs/vault.md``.
    """
    skills_dest = ARTMIND_HOME / ".claude" / "skills"
    opencode_dest = ARTMIND_HOME / ".opencode"

    vault_dir = resolve_vault()
    home_is_vault_resident = (
        vault_dir is not None and ARTMIND_HOME == VaultLayout(vault_dir).artmind_dir
    )

    directories = [
        ARTMIND_HOME,
        DOMAIN_SCHEMAS_DIR,
        LOGS_DIR,
        ARTMIND_DATA_DIR,
        ORIGINALS_DIR,
        MARKDOWNS_DIR,
        JOBS_DIR,
        KG_DIR,
        REFINE_DIR,
        GRAPH_SNAPSHOT_DIR,
        STRUCTURED_DIR,
        STRUCTURED_SNAPSHOT_DIR,
    ]
    if not home_is_vault_resident:
        directories += [skills_dest, opencode_dest]
    for directory in directories:
        directory.mkdir(parents=True, exist_ok=True)

    from artmind import data_model

    data_model.stamp_if_fresh(data_model.MODEL_FILE, data_model.DB_PATH)

    machine_config = ensure_machine_config()
    vault_registry = ensure_vault_registry()

    # Package assets: always refreshed — the package is their source of truth.
    # (Skills/opencode skipped entirely when vault-resident, per the docstring.)
    skills_refreshed = (
        0 if home_is_vault_resident else _seed_tree(
            PACKAGE_SKILLS_DIR, skills_dest, overwrite=True,
            skip=_project_skill_names())
    )
    opencode_refreshed = (
        0 if home_is_vault_resident else _seed_tree(PACKAGE_OPENCODE_DIR, opencode_dest, overwrite=True)
    )
    if home_is_vault_resident:
        # A vault's schemas and meta.yaml are the user's, not package assets:
        # seed only what is missing, exactly as `init` does (see
        # `_seed_vault_domains`).
        _, schemas_copied, meta_refreshed = _seed_vault_domains(DOMAIN_SCHEMAS_DIR, DOMAIN_META_PATH)
    else:
        schemas_copied = _seed_tree(PACKAGE_SCHEMAS_DIR, DOMAIN_SCHEMAS_DIR, overwrite=True)
        # meta.yaml is a single file, not a tree -- seed it the same "package
        # asset, always refreshed" way as skills/opencode/schemas above.
        meta_refreshed = 0
        if PACKAGE_META_YAML.is_file():
            shutil.copy2(PACKAGE_META_YAML, DOMAIN_META_PATH)
            meta_refreshed = 1

    # Fail loudly (Phase 1): a schema missing a mandatory `kind`, or still on
    # the pre-redesign entity_types list, must stop `init` here rather than
    # surface later as a confusing extraction failure.
    validate_all_or_raise()

    return {
        "run_folder": str(ARTMIND_HOME),
        "data_dir": str(ARTMIND_DATA_DIR),
        "machine_config": machine_config,
        "vault_registry": vault_registry,
        "skills_refreshed": skills_refreshed,
        "schemas_copied": schemas_copied,
        "opencode_refreshed": opencode_refreshed,
        "meta_refreshed": meta_refreshed,
    }


# Which schemas a NEW vault starts with. The `banking.*` family is a demo
# corpus's schemas, not a default every knowledge base should inherit
# (docs/vault.md, "Schemas").
STARTER_SCHEMAS = ("general", "personal_journal")


def _seed_vault_domains(schemas_dir: Path, meta_yaml: Path) -> tuple[list[str], int, int]:
    """Seed a vault's schemas and meta-schema -- only what is ABSENT.

    The one rule for what a vault owns, shared by ``scaffold_vault`` (``init``)
    and ``scaffold_run_folder`` when it runs inside a vault (``setup``): only the
    ``STARTER_SCHEMAS``, and never over a file that already exists. A vault's
    schemas are hand-authored and committed (docs/vault.md, "Schemas");
    overwriting one because the package ships a same-named file destroys the
    user's edits. ``artmind init --force`` (``refresh_vault_domains``) is the deliberate reconcile path.

    Returns ``(starter_names, schemas_copied, meta_copied)`` -- the starter
    names are reported whether or not they had to be copied.
    """
    starters: list[str] = []
    copied = 0
    for src in sorted(PACKAGE_SCHEMAS_DIR.glob("*_schema.yaml")):
        name = src.name.removesuffix("_schema.yaml")
        if name not in STARTER_SCHEMAS:
            continue
        dest = schemas_dir / src.name
        if not dest.exists():
            shutil.copy2(src, dest)
            copied += 1
        starters.append(name)

    meta_copied = 0
    if PACKAGE_META_YAML.is_file() and not meta_yaml.exists():
        shutil.copy2(PACKAGE_META_YAML, meta_yaml)
        meta_copied = 1
    return starters, copied, meta_copied

def _uncommitted(root: Path, path: Path) -> bool:
    """True when `path` has changes git cannot restore: modified, staged, or untracked."""
    result = subprocess.run(
        ["git", "status", "--porcelain", "--", str(path)],
        cwd=root, capture_output=True, text=True,
    )
    return result.returncode != 0 or bool(result.stdout.strip())


def refresh_vault_domains(root: Path, names: list[str] | None = None) -> dict:
    """Overwrite a vault's schemas and meta-schema with the packaged versions.

    The deliberate counterpart of ``_seed_vault_domains``, which never touches a
    file that exists. Without ``names`` it refreshes every schema the vault
    already has that the package also ships, plus ``meta.yaml``; with ``names``
    it refreshes just those, adding any the vault lacks.

    A vault's schemas are hand-authored, so nothing is overwritten unless git
    can bring it back: if any target has uncommitted changes the whole call
    raises ``ValueError`` naming them and writes nothing.

    Returns ``{"updated": [...], "added": [...], "unchanged": [...]}`` of file names.
    """
    layout = VaultLayout(Path(root).expanduser().resolve())
    shipped = {src.name.removesuffix("_schema.yaml"): src for src in PACKAGE_SCHEMAS_DIR.glob("*_schema.yaml")}

    targets: list[tuple[Path, Path]] = []
    if names:
        unknown = sorted(set(names) - set(shipped))
        if unknown:
            raise ValueError(f"No packaged schema named {', '.join(unknown)}. Packaged: {', '.join(sorted(shipped))}")
        for name in names:
            targets.append((shipped[name], layout.schemas_dir / shipped[name].name))
    else:
        for name, src in sorted(shipped.items()):
            dest = layout.schemas_dir / src.name
            if dest.exists():
                targets.append((src, dest))
        if PACKAGE_META_YAML.is_file() and layout.meta_yaml.exists():
            targets.append((PACKAGE_META_YAML, layout.meta_yaml))

    result: dict[str, list[str]] = {"updated": [], "added": [], "unchanged": []}
    changing = []
    for src, dest in targets:
        if not dest.exists():
            result["added"].append(dest.name)
        elif dest.read_bytes() == src.read_bytes():
            result["unchanged"].append(dest.name)
        else:
            result["updated"].append(dest.name)
            changing.append(dest)

    dirty = [d.name for d in changing if _uncommitted(layout.root, d)]
    if dirty:
        raise ValueError(
            f"Uncommitted changes in {', '.join(dirty)} -- commit or stash them first so "
            f"git can restore them; nothing was overwritten."
        )

    layout.schemas_dir.mkdir(parents=True, exist_ok=True)
    for src, dest in targets:
        if dest.name in result["unchanged"]:
            continue
        shutil.copy2(src, dest)
    return result


_STARTER_VAULT_YAML = """\
# artmind ingest manifest (docs/vault.md).
#
# `mappings` does two jobs: it says which domain governs a path's extraction,
# AND whether to ingest it at all. An unmapped path is never ingested -- so an
# attachments folder needs no ignore rule, and an unmapped Inbox/ is a drafting
# area where MOVING a note into a mapped folder is what says "this is ready".
#
# First match wins, so put a specific rule above a general one. Paths are globs
# relative to the vault root; `**` matches any depth.
#
# Domain precedence, highest first:
#   --setDomain  >  the file's own _domain frontmatter  >  a mapping  >  --domain
#
# _Inbox/ (created alongside this file) is never ingested regardless of any
# mapping below -- drop drafts there and move them out when ready.
# _Topics/ holds generated topic pages (`artmind topic build`); it is never
# ingested either, whatever the mappings say.
ingest:
  # manual | commit | schedule. Only `manual` acts today. Default manual:
  # nobody should discover automatic LLM spend by surprise.
  trigger: manual
  mappings: []
  #  - path: notes/**
  #    domain: personal_journal
  #  - path: scans/**
  #    domain: general
"""


# A vault's own config holds ONLY what is scoped to this knowledge base
# (docs/vault.md, "Machine-level config"). Deliberately NOT seeded from
# `env.example`: that is the machine-level template, and its uncommented
# `ARTMIND_DATA_DIR=~/artmind_data` would be loaded before paths.py's
# vault-relative default, sending every new vault's data to one shared
# directory -- precisely the coupling the vault model removes.
_DEFAULT_NEO4J_URI = "neo4j://127.0.0.1:7687"
_DEFAULT_NEO4J_USERNAME = "neo4j"
_DEFAULT_NEO4J_DATABASE = "neo4j"

_CONFIG_ENV_TEMPLATE = """\
# artmind — configuration for THIS vault. Gitignored: it holds a password.
#
# Shared identity (LLM provider, API keys, embedding + agent models) lives in
# ~/.artmind/config.env and is inherited by every vault. Anything set here
# overrides it, and a real environment variable overrides both.

# ── this vault's graph ────────────────────────────────────────────────────────
ARTMIND_KG_NEO4J_URI={neo4j_uri}
ARTMIND_KG_NEO4J_USERNAME={neo4j_username}
ARTMIND_KG_NEO4J_PASSWORD={neo4j_password}
ARTMIND_KG_NEO4J_DATABASE={neo4j_database}
# Optional: this graph's Neo4j Browser, so admin-ui's Explore -> Graph tab can open
# a generated query there. Its HTTP port differs from the bolt port above.
# ARTMIND_KG_NEO4J_BROWSER_URL=http://127.0.0.1:7474/browser/

# ── optional ──────────────────────────────────────────────────────────────────
# Beyond `artmind vault new`'s one bootstrap commit and first push, artmind
# never commits, pulls or pushes this vault's git repo -- the Obsidian Git
# plugin owns that (docs/vault.md, "Git: Obsidian Git owns transport").

# Relocate derived data out of the vault. Only needed if the vault lives on a
# sync service that would choke on KG staging and snapshots; the default is
# <vault>/.artmind/data.
# ARTMIND_DATA_DIR=/somewhere/else

# ── query survey ──────────────────────────────────────────────────────────────
# Number of documents `artmind query survey` returns (1-50), for both shapes;
# unset: 50 with --shape brief, 10 with the full shape. An explicit --topDocs wins.
# ARTMIND_SURVEY_TOP_DOCS=50

# Per-leg RRF weights for `artmind query survey` (D=document summaries,
# C=chunk summaries, P=passages).  Specify any subset; missing legs keep
# the default weight of 1.  At least one weight must be > 0.
# ARTMIND_SURVEY_LEG_WEIGHTS=D=1,C=1,P=1

# ── topic build ───────────────────────────────────────────────────────────────
# Default number of documents gathered by `artmind topic build` (1-300).
# An explicit --maxDocs flag wins over this value.
# ARTMIND_TOPIC_MAX_DOCS=150
# Concurrent map calls of `artmind topic build` / `refresh` (1-32, default 8).
# ARTMIND_TOPIC_MAP_CONCURRENCY=8
"""


def _render_config_env(
    *,
    neo4j_uri: str = _DEFAULT_NEO4J_URI,
    neo4j_username: str = _DEFAULT_NEO4J_USERNAME,
    neo4j_password: str = "",
    neo4j_database: str = _DEFAULT_NEO4J_DATABASE,
) -> str:
    """Render this vault's own config.env. Called with no arguments this
    reproduces the old hardcoded starter file exactly (every existing test
    and every plain `artmind init` keeps seeing the same placeholders);
    `artmind vault new` (vault_new.py) supplies real answers from
    neo4j-manager or its flags instead.
    """
    return _CONFIG_ENV_TEMPLATE.format(
        neo4j_uri=neo4j_uri,
        neo4j_username=neo4j_username,
        neo4j_password=neo4j_password,
        neo4j_database=neo4j_database,
    )


def is_artmind_source(root: Path) -> bool:
    """True when `root` is a checkout of artmind's own source tree.

    Making it a vault would add `.artmind/`, `.gitattributes` and a `.gitignore`
    block to the repo, and every `artmind` command run from inside it would then
    anchor to that vault instead of the one the user meant.
    """
    root = Path(root)
    pyproject = root / "pyproject.toml"
    if not (root / "artmind" / "cli.py").is_file() or not pyproject.is_file():
        return False
    try:
        return 'name = "artmind9"' in pyproject.read_text(encoding="utf-8")
    except OSError:
        return False


SOURCE_CHECKOUT_MESSAGE = (
    "{root} is artmind's own source checkout, not a vault; refusing to turn it into one.\n"
    "  Pass your vault's path: `artmind init <vault>` (or cd into it first)."
)


def plan_scaffold_vault(root: Path) -> list[str]:
    """What `scaffold_vault(root)` would write, one line each; writes nothing.

    For `artmind init --dryRun` (registry plan A2). It follows the same seed-only-when-
    absent rules: a line names a file or directory that would be created, a block that
    would be added or replaced, a symlink that would be (re)made, or a plugin file that
    would be copied. An empty list means a re-run would change nothing on disk."""
    root = Path(root).expanduser().resolve()
    if is_artmind_source(root):
        raise ValueError(SOURCE_CHECKOUT_MESSAGE.format(root=root))
    from artmind import data_model
    from artmind.manifest import read_vault_id
    from artmind.vault import gitattributes_would_change, gitignore_would_change

    layout = VaultLayout(root)
    lines: list[str] = []
    for directory in (
        layout.artmind_dir, layout.domains_dir, layout.schemas_dir,
        layout.data_dir, layout.kg_dir, layout.originals_dir, layout.markdowns_dir,
        layout.structured_dir, layout.structured_text_dir, layout.graph_snapshot_dir,
        layout.jobs_dir, layout.refine_dir, layout.logs_dir, layout.skills_dir,
        layout.opencode_agents_dir, layout.inbox_dir,
    ):
        if not directory.exists():
            lines.append(f"create directory {directory}")
    for src in sorted(PACKAGE_SCHEMAS_DIR.glob("*_schema.yaml")):
        if src.name.removesuffix("_schema.yaml") in STARTER_SCHEMAS and not (layout.schemas_dir / src.name).exists():
            lines.append(f"seed schema {layout.schemas_dir / src.name}")
    if PACKAGE_META_YAML.is_file() and not layout.meta_yaml.exists():
        lines.append(f"seed {layout.meta_yaml}")
    if not layout.data_model.exists() and data_model.is_fresh(
        layout.data_model, layout.registry_db, kg_dir=layout.kg_dir,
        same_as=layout.same_as, curation_dir=layout.curation_dir,
    ):
        lines.append(f"stamp {layout.data_model} at model {data_model.CURRENT}")
    if not layout.config_env.exists():
        lines.append(f"create {layout.config_env} (0600)")
    if not layout.vault_yaml.exists():
        lines.append(f"create {layout.vault_yaml}")
    if not layout.vault_yaml.exists() or read_vault_id(root) is None:
        lines.append(f"mint a vault_id into {layout.vault_yaml}")

    def _link_needed(target: Path, src: Path) -> bool:
        return not (target.is_symlink() and target.resolve() == src.resolve())

    skills = [s for s in _vault_skills() if _link_needed(layout.skills_dir / s.name, s)]
    if skills:
        lines.append(f"link {len(skills)} skill(s) into {layout.skills_dir}: {', '.join(s.name for s in skills)}")
    agent_src = PACKAGE_OPENCODE_DIR / "agent"
    agents = [a for a in sorted(agent_src.glob("*.md")) if _link_needed(layout.opencode_agents_dir / a.name, a)] \
        if agent_src.is_dir() else []
    if agents:
        lines.append(f"link {len(agents)} opencode agent(s) into {layout.opencode_agents_dir}")
    if gitignore_would_change(root):
        lines.append(f"write artmind's block into {root / '.gitignore'}")
    if gitattributes_would_change(root):
        lines.append(f"write artmind's block into {root / '.gitattributes'}")
    if not MACHINE_CONFIG_ENV.exists():
        lines.append(f"create machine config {MACHINE_CONFIG_ENV}")
    obsidian = root / ".obsidian"
    source = Path(PACKAGE_OBSIDIAN_PLUGIN_DIR)
    if obsidian.is_dir() and all((source / n).is_file() for n in OBSIDIAN_PLUGIN_FILES):
        dest = obsidian / "plugins" / OBSIDIAN_PLUGIN_ID
        stale = [n for n in OBSIDIAN_PLUGIN_FILES
                 if not (dest / n).is_file() or (dest / n).read_bytes() != (source / n).read_bytes()]
        if stale:
            lines.append(f"copy the artmind Obsidian plugin into {dest}: {', '.join(stale)}")
    return lines


def scaffold_vault(
    root: Path,
    *,
    config_answers: dict | None = None,
) -> dict:
    """Make `root` an artmind vault. Idempotent, and never destructive.

    Package assets are seeded ONLY when absent. This inverts
    `scaffold_run_folder`'s overwrite-always policy for schemas, which was safe
    when one run folder was reseeded from the package but would now clobber
    hand-authored vault schemas (docs/vault.md, "Schemas"). Skills keep their
    always-current property a different way -- they are symlinked to the
    installed copy rather than copied.

    `config_answers` (kwargs for `_render_config_env`; `artmind vault new` supplies
    them) only affects a config.env that doesn't exist yet -- same idempotence
    rule as everything else here.
    """
    root = Path(root).expanduser().resolve()
    if is_artmind_source(root):
        raise ValueError(SOURCE_CHECKOUT_MESSAGE.format(root=root))
    layout = VaultLayout(root)

    for directory in (
        layout.artmind_dir, layout.domains_dir, layout.schemas_dir,
        layout.data_dir, layout.kg_dir, layout.originals_dir, layout.markdowns_dir,
        layout.structured_dir, layout.structured_text_dir, layout.graph_snapshot_dir,
        layout.jobs_dir, layout.refine_dir, layout.logs_dir, layout.skills_dir,
        layout.opencode_agents_dir, layout.inbox_dir,
    ):
        directory.mkdir(parents=True, exist_ok=True)

    seeded_schemas, _, _ = _seed_vault_domains(layout.schemas_dir, layout.meta_yaml)

    # A vault with no registry DB is fresh: its data starts at the current model.
    from artmind import data_model

    data_model.stamp_if_fresh(
        layout.data_model, layout.registry_db,
        kg_dir=layout.kg_dir, same_as=layout.same_as,
        curation_dir=layout.curation_dir,
    )

    if not layout.config_env.exists():
        layout.config_env.write_text(
            _render_config_env(**(config_answers or {})), encoding="utf-8"
        )
        layout.config_env.chmod(0o600)

    if not layout.vault_yaml.exists():
        layout.vault_yaml.write_text(_STARTER_VAULT_YAML, encoding="utf-8")
    # Spec 2026-09-26 §6 A2: minted once, committed, and added to a vault
    # initialised before it existed -- appended, the rest of the file untouched.
    from artmind.manifest import ensure_vault_id

    vault_id, vault_id_minted = ensure_vault_id(root)

    linked = _symlink_skills(layout.skills_dir)
    linked_opencode = _symlink_opencode_agents(layout.opencode_agents_dir)
    gitignore_written = write_gitignore(root)
    gitattributes_written = write_gitattributes(root)
    machine_config = ensure_machine_config()
    obsidian_plugin = install_obsidian_plugin(root)

    return {
        "vault": str(root),
        "schemas": seeded_schemas,
        "skills": linked,
        "opencode_agents": linked_opencode,
        "gitignore": gitignore_written,
        "gitattributes": gitattributes_written,
        "machine_config": machine_config,
        "vault_id": vault_id,
        "vault_id_minted": vault_id_minted,
        "obsidian_plugin": obsidian_plugin,
    }


OBSIDIAN_PLUGIN_ID = "artmind"
OBSIDIAN_PLUGIN_FILES = ("main.js", "manifest.json", "styles.css")


def _plugin_version(manifest: Path) -> str | None:
    import json

    try:
        return json.loads(manifest.read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError, AttributeError):
        return None


def enable_obsidian_plugin(obsidian: Path, plugin_id: str) -> str:
    """List `plugin_id` in `<obsidian>/community-plugins.json`, the file Obsidian
    reads at startup to decide which community plugins run.

    Returns "added", "already", or "failed" -- the file is unreadable or not a
    JSON list, and is left alone rather than rewritten.
    """
    import json

    enabled_file = Path(obsidian) / "community-plugins.json"
    try:
        enabled = json.loads(enabled_file.read_text(encoding="utf-8")) if enabled_file.is_file() else []
        if not isinstance(enabled, list):
            raise ValueError("not a list")
    except (OSError, ValueError):
        return "failed"
    if plugin_id in enabled:
        return "already"
    enabled_file.write_text(json.dumps([*enabled, plugin_id], indent=2), encoding="utf-8")
    return "added"


def install_obsidian_plugin(root: Path, source: Path | None = None) -> dict:
    """Install the packaged Obsidian plugin into `root`'s `.obsidian/`, and
    enable it. Every run, like any package asset: the three build files are
    replaced (only when their bytes differ), so a vault always runs the plugin
    matching THIS machine's artmind. The plugin's own `data.json` (its
    settings) is never touched.

    Nothing happens without `.obsidian/`: creating Obsidian's config folder is
    Obsidian's job, and a folder never opened in Obsidian has no use for it.
    The folder is gitignored (`GITIGNORE_BLOCK`), so each machine installs its
    own build rather than pulling the other machine's.

    Enabling means listing the id in `.obsidian/community-plugins.json`, which
    Obsidian reads at startup -- so a running Obsidian needs a reload to pick
    up either change, and community plugins must be on for the vault (Obsidian
    asks once; artmind does not flip that switch). An unreadable
    `community-plugins.json` is left alone rather than rewritten.

    Returns `{status, version, previous, enabled}`: status is "installed",
    "updated", "current", "no_obsidian" or "not_packaged" (a build without
    the plugin staged -- see `just obsidian-plugin-build`); enabled is
    "added", "already", "failed" or None when nothing was installed.
    """
    source = Path(source or PACKAGE_OBSIDIAN_PLUGIN_DIR)
    result: dict = {"status": None, "version": None, "previous": None, "enabled": None}
    obsidian = Path(root) / ".obsidian"
    if not obsidian.is_dir():
        result["status"] = "no_obsidian"
        return result
    if not all((source / name).is_file() for name in OBSIDIAN_PLUGIN_FILES):
        result["status"] = "not_packaged"
        return result

    dest = obsidian / "plugins" / OBSIDIAN_PLUGIN_ID
    existed = (dest / "manifest.json").is_file()
    result["previous"] = _plugin_version(dest / "manifest.json") if existed else None
    result["version"] = _plugin_version(source / "manifest.json")
    dest.mkdir(parents=True, exist_ok=True)
    changed = False
    for name in OBSIDIAN_PLUGIN_FILES:
        target = dest / name
        data = (source / name).read_bytes()
        if not target.is_file() or target.read_bytes() != data:
            target.write_bytes(data)
            changed = True
    result["status"] = "current" if not changed else ("updated" if existed else "installed")

    result["enabled"] = enable_obsidian_plugin(obsidian, OBSIDIAN_PLUGIN_ID)
    return result


def _symlink_skills(dest: Path) -> list[str]:
    """Symlink each packaged skill into the vault's `.claude/skills/`.

    Symlinks rather than copies so an artmind upgrade reaches every vault with
    no re-seeding and no N-copies-to-update problem -- the same pattern the
    checkout already uses (see CLAUDE.md). Where symlinks are unavailable
    (Windows without privileges, some sync services) fall back to a copy; the
    cost is that upgrades then need an explicit refresh.
    """
    linked: list[str] = []
    for src in _vault_skills():
        target = dest / src.name
        if target.is_symlink() or target.exists():
            if target.is_symlink() and target.resolve() == src.resolve():
                linked.append(src.name)
                continue
            if target.is_symlink() or target.is_file():
                target.unlink()
            else:
                shutil.rmtree(target)
        try:
            target.symlink_to(src, target_is_directory=True)
        except OSError:
            shutil.copytree(src, target)
        linked.append(src.name)
    return linked


def _symlink_opencode_agents(dest: Path) -> list[str]:
    """Symlink each packaged opencode agent (persona) `.md` file into the
    vault's `.opencode/agent/`.

    Same rationale as ``_symlink_skills``: a symlink rather than a copy means
    an artmind upgrade reaches every vault with no re-seeding. Files, not
    directories, since ``PACKAGE_OPENCODE_DIR / "agent"`` holds flat `.md`
    personas (``artmind.md``, ``artmind-admin.md``), unlike the per-skill
    subdirectories under ``PACKAGE_SKILLS_DIR``.
    """
    src_dir = PACKAGE_OPENCODE_DIR / "agent"
    linked: list[str] = []
    if not src_dir.is_dir():
        return linked
    for src in sorted(src_dir.glob("*.md")):
        target = dest / src.name
        if target.is_symlink() or target.exists():
            if target.is_symlink() and target.resolve() == src.resolve():
                linked.append(src.name)
                continue
            target.unlink()
        try:
            target.symlink_to(src)
        except OSError:
            shutil.copy2(src, target)
        linked.append(src.name)
    return linked


ENTITY_NAME_FT_PROPERTIES = ("name", "description", "aliases")
_ENTITY_NAME_FT_CREATE = (
    "CREATE FULLTEXT INDEX entity_name_ft IF NOT EXISTS FOR (e:Entity) "
    "ON EACH [e.name, e.description, e.aliases]"
)


def _ensure_entity_name_ft(session) -> None:
    """`entity_name_ft` over name, description and aliases (a LIST<STRING>).

    Neo4j cannot change an index's properties, and `IF NOT EXISTS` keeps an older
    `[name, description]` index as it is, so an index without `aliases` is dropped
    and created again. Neo4j fills the new index in the background.
    """
    rows = session.run(
        "SHOW FULLTEXT INDEXES YIELD name, properties WHERE name = 'entity_name_ft' RETURN properties"
    ).data()
    if rows and set(ENTITY_NAME_FT_PROPERTIES) - set(rows[0].get("properties") or ()):
        session.run("DROP INDEX entity_name_ft IF EXISTS")
    session.run(_ENTITY_NAME_FT_CREATE)


def _setup_neo4j(session, embedding_dim: int) -> None:
    # ── Uniqueness constraints ────────────────────────────────────────────────
    session.run(
        "CREATE CONSTRAINT document_id IF NOT EXISTS FOR (n:Document) REQUIRE n.id IS UNIQUE"
    )
    session.run(
        "CREATE CONSTRAINT chunk_id IF NOT EXISTS FOR (n:DocChunk) REQUIRE n.id IS UNIQUE"
    )
    session.run(
        "CREATE CONSTRAINT user_chat_id IF NOT EXISTS FOR (n:UserChat) REQUIRE n.id IS UNIQUE"
    )
    session.run(
        "CREATE CONSTRAINT conflict_id IF NOT EXISTS FOR (n:Conflict) REQUIRE n.id IS UNIQUE"
    )

    # ── History labels (Phase 4) ──────────────────────────────────────────────
    # A document, its chunks, and its observations carry these labels — instead
    # of :Document/:DocChunk/:Observation — for exactly as long as they are
    # `history` rather than `latest`. There is no `_status` property backing
    # this; the label swap (docs retire/restore, and re-ingest superseding a
    # prior version) IS the state. Same id shape as the base label, so the same
    # uniqueness constraint applies — a node only ever carries one of the pair.
    session.run(
        "CREATE CONSTRAINT document_history_id IF NOT EXISTS FOR (n:DocumentHistory) REQUIRE n.id IS UNIQUE"
    )
    session.run(
        "CREATE CONSTRAINT chunk_history_id IF NOT EXISTS FOR (n:DocChunkHistory) REQUIRE n.id IS UNIQUE"
    )
    session.run(
        "CREATE CONSTRAINT passage_id IF NOT EXISTS FOR (n:DocPassage) REQUIRE n.id IS UNIQUE"
    )
    session.run(
        "CREATE CONSTRAINT passage_history_id IF NOT EXISTS FOR (n:DocPassageHistory) REQUIRE n.id IS UNIQUE"
    )
    session.run(
        "CREATE CONSTRAINT summary_id IF NOT EXISTS FOR (n:DocSummary) REQUIRE n.id IS UNIQUE"
    )
    session.run(
        "CREATE CONSTRAINT summary_history_id IF NOT EXISTS FOR (n:DocSummaryHistory) REQUIRE n.id IS UNIQUE"
    )
    session.run(
        "CREATE CONSTRAINT observation_history_id IF NOT EXISTS FOR (n:ObservationHistory) REQUIRE n.id IS UNIQUE"
    )
    # A retracted `artmind update` (its `update__*` staging folder deleted):
    # the UserChat keeps its id under the History label, like a Document.
    session.run(
        "CREATE CONSTRAINT user_chat_history_id IF NOT EXISTS FOR (n:UserChatHistory) REQUIRE n.id IS UNIQUE"
    )
    session.run(
        "CREATE INDEX document_history_domain IF NOT EXISTS FOR (n:DocumentHistory) ON (n._domain)"
    )
    session.run(
        "CREATE INDEX chunk_history_doc_id IF NOT EXISTS FOR (n:DocChunkHistory) ON (n.doc_id)"
    )
    session.run(
        "CREATE INDEX chunk_history_domain IF NOT EXISTS FOR (n:DocChunkHistory) ON (n._domain)"
    )

    # ── The observation zone ──────────────────────────────────────────────────
    # :Observation is the immutable record of what one chunk of one document
    # version asserted. It carries NO :Entity label and NO class label, which is
    # what keeps it structurally out of entity_embedding and entity_name_ft --
    # no predicate to forget, no index to filter. Its id is a hash of
    # (chunk, canonical name, class, domain), so the constraint below also
    # guarantees a re-write cannot duplicate.
    session.run(
        "CREATE CONSTRAINT observation_id IF NOT EXISTS FOR (n:Observation) REQUIRE n.id IS UNIQUE"
    )
    # The projection rebuild reads observations by aggregate key; the label
    # alone means latest now, so there is no status column to compose with —
    # see `projection.read_latest_observations`. The version transition and
    # affected-key capture read them by doc_id. `entity-history` (Phase 4) is
    # the one reader that spans both labels, hence the ObservationHistory
    # mirrors below.
    session.run(
        "CREATE INDEX observation_key IF NOT EXISTS FOR (n:Observation) ON (n.key)"
    )
    session.run(
        "CREATE INDEX observation_doc_id IF NOT EXISTS FOR (n:Observation) ON (n.doc_id)"
    )
    session.run(
        "CREATE INDEX observation_domain IF NOT EXISTS FOR (n:Observation) ON (n._domain)"
    )
    session.run(
        "CREATE INDEX observation_history_key IF NOT EXISTS FOR (n:ObservationHistory) ON (n.key)"
    )
    session.run(
        "CREATE INDEX observation_history_doc_id IF NOT EXISTS FOR (n:ObservationHistory) ON (n.doc_id)"
    )
    session.run(
        "CREATE INDEX observation_history_domain IF NOT EXISTS FOR (n:ObservationHistory) ON (n._domain)"
    )
    # Entity.key backs the full-rebuild sweep and the scoped embed sweep.
    session.run(
        "CREATE INDEX entity_key IF NOT EXISTS FOR (n:Entity) ON (n.key)"
    )
    # The embed sweep matches on `embedding IS NULL OR embedding_stale`.
    session.run(
        "CREATE INDEX entity_embedding_stale IF NOT EXISTS FOR (n:Entity) ON (n.embedding_stale)"
    )

    # ── Entity._id: unique constraint, or a plain index as fallback ───────────
    # Exact-id lookup is the query layer's primary retrieval path, so this must
    # be backed by an index either way. Since Phase 3 an Entity's id is
    # sha256(canonical_name | entity_class | domain) and the projection MERGEs
    # on it, so duplicates cannot arise from a fresh graph — but a graph
    # carrying pre-Phase-3 random uuids may still hold them, and there the
    # constraint cannot be created. The plain index keeps lookups fast until a
    # full rebuild replaces those ids. Prefixed `_id` (Phase 4) — see
    # `_domain` below for why: both are artmind-owned, unlike the
    # extraction-contract fields (name/description/entity_class/type/context/
    # aliases), which stay unprefixed because the whole query layer reads them.
    try:
        session.run(
            "CREATE CONSTRAINT entity_id IF NOT EXISTS FOR (n:Entity) REQUIRE n._id IS UNIQUE"
        )
        entity_id_schema = "entity_id (unique)"
    except Exception:
        session.run("CREATE INDEX entity_id_idx IF NOT EXISTS FOR (n:Entity) ON (n._id)")
        entity_id_schema = "entity_id_idx (fallback index; duplicate Entity._id values exist)"

    # ── Composite index for exact 3-field entity upserts ──────────────────────
    session.run(
        "CREATE INDEX entity_lookup IF NOT EXISTS FOR (n:Entity) ON (n.name, n.entity_class, n._domain)"
    )

    # ── Single-property indexes for domain filtering (used by nearly every query) ─
    session.run(
        "CREATE INDEX entity_domain IF NOT EXISTS FOR (n:Entity) ON (n._domain)"
    )
    session.run(
        "CREATE INDEX document_domain IF NOT EXISTS FOR (n:Document) ON (n._domain)"
    )
    # Path-based logical identity (A1c): the lookup re-ingest uses to reuse a
    # document's physical id and bump its version instead of minting a duplicate.
    session.run(
        "CREATE INDEX document_logical_id IF NOT EXISTS FOR (n:Document) ON (n.logical_id)"
    )
    session.run(
        "CREATE INDEX chunk_domain IF NOT EXISTS FOR (n:DocChunk) ON (n._domain)"
    )
    # DocPassage (spec 2026-10-31 §3.4): chunk_id for MaxP / re-split, doc_id for the
    # lifecycle label swaps, _domain for the sweep and the fulltext leg's filter.
    session.run("CREATE INDEX passage_chunk_id IF NOT EXISTS FOR (n:DocPassage) ON (n.chunk_id)")
    session.run("CREATE INDEX passage_doc_id IF NOT EXISTS FOR (n:DocPassage) ON (n.doc_id)")
    session.run("CREATE INDEX passage_domain IF NOT EXISTS FOR (n:DocPassage) ON (n._domain)")
    session.run("CREATE INDEX passage_history_doc_id IF NOT EXISTS FOR (n:DocPassageHistory) ON (n.doc_id)")
    # DocSummary (spec 2026-11-01 §1.4): doc_id for the commit's retire and the lifecycle swap.
    session.run("CREATE INDEX summary_doc_id IF NOT EXISTS FOR (n:DocSummary) ON (n.doc_id)")
    session.run("CREATE INDEX summary_history_doc_id IF NOT EXISTS FOR (n:DocSummaryHistory) ON (n.doc_id)")
    # Content-addressed block hash (A1a); the signal a later delta classifier (A4)
    # keys on to tell changed blocks from unchanged ones across re-ingest.
    session.run(
        "CREATE INDEX chunk_block_hash IF NOT EXISTS FOR (n:DocChunk) ON (n.block_hash)"
    )
    session.run(
        "CREATE INDEX user_chat_domain IF NOT EXISTS FOR (n:UserChat) ON (n._domain)"
    )

    # ── Temporal range indexes (canonical valid-time) ─────────────────────────
    # event_at (+ its index) is gone — for an occurrent entity `_valid_from` IS
    # the event date, so a second axis was redundant; `timeline` (Phase 4) is
    # re-specified as a preset over entity_listing ordered by `_valid_from`.
    # Valid time is stored only under the prefixed names (spec 2026-11-15 §7.1).
    # The old indexes on unprefixed `valid_from`/`valid_to` are dropped by the
    # migration pack, not here.
    # New names: the old indexes hold `<stem>_valid_from` / `<stem>_valid_to`, and IF NOT EXISTS
    # would skip a new index under an existing name.
    for label, stem in (("Entity", "entity"), ("DocChunk", "chunk"), ("Document", "document")):
        for prop in ("_valid_from", "_valid_to"):
            session.run(f"CREATE INDEX {stem}_prefixed{prop} IF NOT EXISTS FOR (n:{label}) ON (n.{prop})")
    session.run("CREATE INDEX conflict_status IF NOT EXISTS FOR (n:Conflict) ON (n.status)")

    # ── 2-field composite for name+domain entity lookups (ingest/update writes) ─
    session.run(
        "CREATE INDEX entity_name_domain IF NOT EXISTS FOR (n:Entity) ON (n.name, n._domain)"
    )

    # ── DocChunk.doc_id for chunk-to-document joins and deletes ───────────────
    session.run(
        "CREATE INDEX chunk_doc_id IF NOT EXISTS FOR (n:DocChunk) ON (n.doc_id)"
    )

    # ── Filing taxonomy (ADR 0010): project, area filtering on Document and DocChunk ─
    session.run(
        "CREATE INDEX document_project IF NOT EXISTS FOR (n:Document) ON (n.project)"
    )
    session.run(
        "CREATE INDEX document_area IF NOT EXISTS FOR (n:Document) ON (n.area)"
    )
    session.run(
        "CREATE INDEX chunk_project IF NOT EXISTS FOR (n:DocChunk) ON (n.project)"
    )
    session.run(
        "CREATE INDEX chunk_area IF NOT EXISTS FOR (n:DocChunk) ON (n.area)"
    )

    # ── A3: Graph indices for scoped graph-view re-queries (ADRs 0004/0008) ──
    # graph-view Cards are always filtered subviews. The Card's re-query after
    # a change event repeats the same filter, so composite indexes on the
    # most-frequent (label, filter-property) combos keep re-queries fast at scale.

    # Entity: (entity_class, domain) — pattern1/4/8/9 filter by class + domain;
    # entity_class alone shows up in entity_context / refine passes. The existing
    # entity_lookup composite is (name, entity_class, domain) which can't be
    # used when name is unknown, so this leading-column composite fills the gap.
    session.run(
        "CREATE INDEX entity_class_domain IF NOT EXISTS FOR (n:Entity) ON (n.entity_class, n._domain)"
    )
    session.run(
        "CREATE INDEX entity_class IF NOT EXISTS FOR (n:Entity) ON (n.entity_class)"
    )

    # Document: (project, domain) composite — filing_listing scoped by both;
    # (area, domain) likewise. Also plain area for area-only filters.
    session.run(
        "CREATE INDEX document_project_domain IF NOT EXISTS FOR (n:Document) ON (n.project, n._domain)"
    )
    session.run(
        "CREATE INDEX document_area_domain IF NOT EXISTS FOR (n:Document) ON (n.area, n._domain)"
    )

    # DocChunk: (project, domain) composite — vector-text / chunk queries scoped
    # to a project stay index-backed instead of falling to a domain scan + filter.
    session.run(
        "CREATE INDEX chunk_project_domain IF NOT EXISTS FOR (n:DocChunk) ON (n.project, n._domain)"
    )
    session.run(
        "CREATE INDEX chunk_area_domain IF NOT EXISTS FOR (n:DocChunk) ON (n.area, n._domain)"
    )

    # DocChunk: (doc_id, id) composite — chunks_by_id's ±N neighbor window
    # fetches all siblings of doc_id then ORDER BY id. The composite lets the
    # planner index-scan in reading order without a separate sort.
    session.run(
        "CREATE INDEX chunk_doc_id_id IF NOT EXISTS FOR (n:DocChunk) ON (n.doc_id, n.id)"
    )

    # Document: plain name index — pattern10 does CONTAINS on name, which the
    # name fulltext (document_name_ft below) is better for; a plain name index
    # is cheap and helps exact-name lookups elsewhere (docs commands, provenance).
    session.run(
        "CREATE INDEX document_name IF NOT EXISTS FOR (n:Document) ON (n.name)"
    )

    # ── Vector indexes ────────────────────────────────────────────────────────
    # Filter property `_domain` lets vector-text filter inside SEARCH (Neo4j >= 2026.02).
    session.run(
        f"CREATE VECTOR INDEX passage_embedding IF NOT EXISTS "
        f"FOR (p:DocPassage) ON p.embedding WITH [p._domain] "
        f"OPTIONS {{indexConfig: {{`vector.dimensions`: {embedding_dim}, "
        f"`vector.similarity_function`: 'cosine'}}}}"
    )
    session.run(
        f"CREATE VECTOR INDEX summary_embedding IF NOT EXISTS "
        f"FOR (s:DocSummary) ON s.embedding WITH [s._domain, s.level] "
        f"OPTIONS {{indexConfig: {{`vector.dimensions`: {embedding_dim}, "
        f"`vector.similarity_function`: 'cosine'}}}}"
    )
    session.run(
        f"CREATE VECTOR INDEX user_chat_embedding IF NOT EXISTS "
        f"FOR (c:UserChat) ON (c.embedding) "
        f"OPTIONS {{indexConfig: {{`vector.dimensions`: {embedding_dim}, "
        f"`vector.similarity_function`: 'cosine'}}}}"
    )
    session.run(
        f"CREATE VECTOR INDEX entity_embedding IF NOT EXISTS "
        f"FOR (e:Entity) ON (e.embedding) "
        f"OPTIONS {{indexConfig: {{`vector.dimensions`: {embedding_dim}, "
        f"`vector.similarity_function`: 'cosine'}}}}"
    )
    # Name-only vector (name + short aliases, `ingest.name_embedding_text`): the
    # per-name lookup before canonicalization compares a bare extracted name with
    # it. `entity_embedding` holds `name: description` and matches a bare name poorly.
    session.run(
        f"CREATE VECTOR INDEX entity_name_embedding IF NOT EXISTS "
        f"FOR (e:Entity) ON (e.name_embedding) "
        f"OPTIONS {{indexConfig: {{`vector.dimensions`: {embedding_dim}, "
        f"`vector.similarity_function`: 'cosine'}}}}"
    )

    # ── Fulltext indexes ──────────────────────────────────────────────────────
    try:
        session.run(
            "CREATE FULLTEXT INDEX passage_text_ft IF NOT EXISTS FOR (p:DocPassage) ON EACH [p.text]"
        )
        session.run(
            "CREATE FULLTEXT INDEX summary_text_ft IF NOT EXISTS FOR (s:DocSummary) ON EACH [s.text]"
        )
        session.run(
            "CREATE FULLTEXT INDEX user_chat_text_ft IF NOT EXISTS FOR (c:UserChat) ON EACH [c.raw_text]"
        )
        _ensure_entity_name_ft(session)
        # A3: Document.name + .title fulltext — pattern10's CONTAINS query and any
        # canvas graph-view / provenance Card that resolves a document by name benefit
        # from a fulltext index over a filter scan on a growing document set.
        session.run(
            "CREATE FULLTEXT INDEX document_name_ft IF NOT EXISTS FOR (d:Document) ON EACH [d.name, d.title]"
        )
    except Exception:
        pass

    # ── Relationship property index (Phase 4) ─────────────────────────────────
    # 249 free-text Entity-Entity relationship types collapsed to one
    # RELATES_TO {rel_type}: this is what keeps rel_type lookups index-backed
    # without needing one Neo4j type per relationship kind.
    session.run(
        "CREATE INDEX relates_to_type IF NOT EXISTS FOR ()-[r:RELATES_TO]-() ON (r.rel_type)"
    )

    # ── Structured-store catalogue (Table/TableColumn/EntityClass) ────────────
    # MERGE keys are synthetic composite `key` props (not node-key constraints,
    # which are Enterprise-only). These labels are distinct from :Entity by
    # design — never carry :Entity — so they stay out of query graph
    # pattern*/vector search/metadata.
    session.run(
        "CREATE CONSTRAINT cat_table_key IF NOT EXISTS FOR (n:Table) REQUIRE n.key IS UNIQUE"
    )
    session.run(
        "CREATE CONSTRAINT cat_column_key IF NOT EXISTS FOR (n:TableColumn) REQUIRE n.key IS UNIQUE"
    )
    session.run(
        "CREATE CONSTRAINT cat_entityclass_key IF NOT EXISTS FOR (n:EntityClass) REQUIRE n.key IS UNIQUE"
    )
    session.run(
        "CREATE INDEX cat_table_domain IF NOT EXISTS FOR (n:Table) ON (n._domain)"
    )

    # ── Curation (Phase 6) ──────────────────────────────────────────────────
    # :Synthesis is keyed on the ENTITY's own deterministic id (see
    # projection.load_synthesis_batch) — a sibling node, not an Entity
    # subtype, so it survives a rebuild's MERGE + property-clear untouched.
    session.run(
        "CREATE CONSTRAINT synthesis_id IF NOT EXISTS FOR (n:Synthesis) REQUIRE n.id IS UNIQUE"
    )
    # :SameAsProposal — the review queue `sameas propose/list/approve/reject`
    # operates over. id is deterministic (canonical + sorted members), so
    # re-proposing an identical group MERGEs rather than duplicating.
    session.run(
        "CREATE CONSTRAINT sameas_proposal_id IF NOT EXISTS FOR (n:SameAsProposal) REQUIRE n.id IS UNIQUE"
    )
    session.run(
        "CREATE INDEX sameas_proposal_status IF NOT EXISTS FOR (n:SameAsProposal) ON (n.status)"
    )
    # :ProjectionState — a singleton (id='singleton') recording same_as.yaml's
    # hash, the schema-set hash, and the last FULL rebuild time, for
    # `projection status`'s drift check. No uniqueness constraint needed (a
    # single MERGE key), but an index keeps the lookup index-backed.
    session.run(
        "CREATE INDEX projection_state_id IF NOT EXISTS FOR (n:ProjectionState) ON (n.id)"
    )
    # :DomainState -- one node per domain holding the generation every graph
    # writer bumps in its own transaction (spec 2026-11-02 §3).
    from artmind.catalogue.state import CONSTRAINT_CYPHER as domain_state_constraint

    session.run(domain_state_constraint)
    # :ArtmindSyncState -- one node per vault, the graph's `vault sync`
    # bookmark (spec 2026-09-26 §6 A2). The statement lives with the rest of
    # that node's Cypher, in artmind/sync_state.py.
    from artmind.sync_state import CONSTRAINT_CYPHER as sync_state_constraint

    session.run(sync_state_constraint)

    # One-time backfill: every :Conflict written before this phase by the
    # pairwise adjudicator carries no `_source` at all (the rebuild's own
    # conflicts have always been tagged `_source: 'projection'` since Phase
    # 3). Now that new adjudicator conflicts are tagged `_source:
    # 'adjudicator'` too, an untagged Conflict can only be a pre-Phase-6
    # adjudicator node — "unify on one :Conflict producer" means every
    # :Conflict has a recognized `_source`, not that old ones get deleted.
    session.run(
        "MATCH (c:Conflict) WHERE c._source IS NULL SET c._source = 'adjudicator'"
    )

    return {"entity_id_schema": entity_id_schema}


def setup_all() -> dict:
    """Initialize SQLite tables and Neo4j constraints/indexes.

    Safe to call at any time — all operations are idempotent (IF NOT EXISTS).
    Returns a summary of what was set up.
    """
    scaffold = scaffold_run_folder()
    env = load_env()
    embedding_dim = int(env.get("ARTMIND_KG_EMBEDDING_DIMENSIONS", "768"))

    _init_db()

    with neo4j_session() as session:
        neo4j_notes = _setup_neo4j(session, embedding_dim)
        # Temporary (spec 2026-10-31 §3.6): delete with artmind/migrations/chunk_vectors_to_passages.py.
        from artmind.migrations import chunk_vectors_to_passages

        legacy = chunk_vectors_to_passages.run(session)
        # Temporary (spec 2026-11-10 §5.2): delete with artmind/migrations/drop_topic_page_graph_copy.py.
        from artmind.migrations import drop_topic_page_graph_copy

        topic_copy = drop_topic_page_graph_copy.run(session)

    return {
        "scaffold": scaffold,
        "sqlite": "ok",
        "legacy_chunk_vectors": legacy,
        "topic_page_graph_copy": topic_copy,
        "neo4j_constraints": [
            "document_id",
            "chunk_id",
            "passage_id",
            "passage_history_id",
            "summary_id",
            "summary_history_id",
            "user_chat_id",
            "conflict_id",
            "document_history_id",
            "chunk_history_id",
            "observation_history_id",
            "user_chat_history_id",
            "observation_id",
            neo4j_notes["entity_id_schema"],
            "cat_table_key",
            "cat_column_key",
            "cat_entityclass_key",
            "synthesis_id",
            "sameas_proposal_id",
            "artmind_sync_state_vault_id",
        ],
        "neo4j_indexes": [
            "entity_lookup",
            "entity_domain",
            "entity_name_domain",
            "entity_class",
            "entity_class_domain",
            "entity_key",
            "entity_embedding_stale",
            "document_domain",
            "document_logical_id",
            "document_project",
            "document_area",
            "document_project_domain",
            "document_area_domain",
            "document_name",
            "document_history_domain",
            "chunk_domain",
            "chunk_block_hash",
            "chunk_doc_id",
            "chunk_doc_id_id",
            "chunk_project",
            "chunk_area",
            "chunk_project_domain",
            "chunk_area_domain",
            "chunk_history_doc_id",
            "chunk_history_domain",
            "passage_chunk_id",
            "passage_doc_id",
            "passage_domain",
            "passage_history_doc_id",
            "summary_doc_id",
            "summary_history_doc_id",
            "user_chat_domain",
            "observation_key",
            "observation_doc_id",
            "observation_domain",
            "observation_history_key",
            "observation_history_doc_id",
            "observation_history_domain",
            "entity_prefixed_valid_from",
            "entity_prefixed_valid_to",
            "chunk_prefixed_valid_from",
            "chunk_prefixed_valid_to",
            "document_prefixed_valid_from",
            "document_prefixed_valid_to",
            "conflict_status",
            "cat_table_domain",
            "relates_to_type",
            "sameas_proposal_status",
            "projection_state_id",
        ],
        "neo4j_vector_indexes": [
            f"passage_embedding (dim={embedding_dim}, filter: _domain)",
            f"summary_embedding (dim={embedding_dim}, filter: _domain, level)",
            f"user_chat_embedding (dim={embedding_dim})",
            f"entity_embedding (dim={embedding_dim})",
            f"entity_name_embedding (dim={embedding_dim})",
        ],
        "neo4j_fulltext_indexes": ["passage_text_ft", "summary_text_ft", "user_chat_text_ft", "entity_name_ft", "document_name_ft"],
    }
