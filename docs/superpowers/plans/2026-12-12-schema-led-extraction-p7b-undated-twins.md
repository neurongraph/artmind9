# Schema-led extraction P7b: undated occasion twins — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** an undated (or coarser-dated) occasion that another document dates is linked to its dated twin with
`SAME_AS` (member → canonical), found by a sweep that links strong matches automatically and proposes the
rest, and every reader that counts happenings counts the canonical once and takes its date.

**Architecture:** the link is a same-as group of a new **link** kind in `same_as.yaml`, so it travels with the
vault and survives every projection rebuild (today a same-class group is always merged, and graph-only
`SAME_AS` edges are cleared by each rebuild). `identity_refusal` accepts an occasion group only in link mode and
only for an undated or containing-coarser member against one dated canonical. A new module
`artmind/twins.py` finds candidates on graph evidence and decides auto-link or proposal; a new command
`artmind sameas twins` runs it (tier 1, `--dryRun`). Readers fold a member into its canonical with one
shared Cypher fragment.

**Tech stack:** Python 3.14, Click, Neo4j (mocked in tests; assert on Cypher and params), pytest.

**Decisions:** roadmap `docs/superpowers/plans/2026-12-11-schema-led-extraction-roadmap.md`, section
"Undated occasion twins: decisions (user, 2026-12-12)". Do not reopen them. **Spec:**
`docs/superpowers/specs/2026-12-10-extraction-redesign-design.md` §7.4 (occasion contract), §8.1 (an
undated occasion is never given the document date). **Case:** kgx_bank_d (Neo4j :7701; public
CASE-2026-041 notes): two assessments show as six entities, "service disabled" as two.

---

## Design notes (decided here, flagged to the user)

1. **Where a link lives: `same_as.yaml`, as `mode: link`.** A group entry gains an optional `mode: link`.
   `same_as.load_groups` keeps returning plain key lists for every caller that exists today; a new
   `same_as.load_link_groups()` returns the canonical-first groups whose mode is `link`, and
   `load_groups()` keeps returning them too (so `validate_groups`' one-claim-per-key rule, `groups_touching`,
   `affected_keys` and `vault sync`'s group diff all see them unchanged). `projection._plan_groups` takes the
   set of link-mode canonicals and turns every member of such a group into a **link**, whatever its class or
   domain. Nothing else in the projection changes: `_sync_same_as_links_batch` already writes the edge, and
   `_clear_same_as_batch` already removes it when the group goes. The member keeps its own Entity, its own
   observations and edges (decision 1).
2. **Identity rule (decisions 2 and 4).** `identity_refusal(canonical, members, mode="merge")` keeps today's
   behaviour for `merge`. With `mode="link"` and an occasion class, it accepts the group when:
   - every member and the canonical share one class and one domain family (the part before the first `.`);
   - the canonical has a date token (`split_occasion(name)[1]` is not None);
   - every member's token is None (undated: `name#d-…`, no `~token`) or **contains** the canonical's token
     (`twins.token_contains(member_token, canonical_token)`: `2026-07` contains `2026-07-02`; `2026` contains
     `2026-Q3` and `2026-H2`; `2026-Q3` contains `2026-07` and `2026-07-02`; equal tokens are not a link, they
     are an ordinary merge).
   Refusal reasons: `"identity:occasion (link needs a dated canonical)"`,
   `"identity:occasion (link member dated outside its canonical)"`, `"identity:occasion (link across classes)"`.
   A name class keeps today's rule in either mode. A category or part class is refused in either mode.
3. **Evidence (decision 2).** For an occasion class with roles declared (`schema_validate.declares_roles`),
   each member candidate `m` (undated or coarser) is scored against each dated entity `c` of the same class and
   domain family:
   - **required** (else not a candidate): `c` is not itself a link member; `m` is in no same-as group.
   - `after_document`: `c`'s date is later than the latest `_doc_valid_from` of `m`'s observations (a stale
     header date, or a later happening of the same name). Such a candidate may be **proposed, never linked
     automatically** (user, 2026-12-12).
   - `who_where`: at least one shared `who` or `where` RELATES_TO target (by entity `_id`).
   - `values`: count of declared non-temporal property keys that both carry with equal normalised values
     (`str(v).strip().casefold()`); `values_differ`: count of such keys present on both with different values.
   - `name`: `twins.name_similarity(a, b)`, the token-set Jaccard of the normalised names with stopwords and
     digits kept (no embedding call; deterministic, testable). `name_exact`: normalised names equal.
   - `about`: at least one shared `about` target (weak, recorded only).
   A candidate with `values_differ > 0` is dropped (two different counts are two assessments).
   **Strong** = the only candidate left for `m`, not `after_document`, and (`who_where` and `values ≥ 1`) or
   `name_exact` or (`name ≥ 0.8` and `who_where`). Strong → link automatically. A candidate that would be
   strong but is `after_document` → a proposal. Any other candidate left with
   `name ≥ 0.3` or (`who_where` and `values ≥ 1`) → a proposal (`source="twins"`, reason naming the evidence).
   Two or more candidates → one proposal per candidate pair is **not** made: the best by
   (`values`, `who_where`, `name`) is proposed, the rest counted in `ambiguous`.
   Thresholds are constants in `twins.py` (`STRONG_NAME`, `PROPOSE_NAME`), tuned on the pilot in Task 9.
4. **The sweep runs on demand and from the servers (decision 2).** `artmind sameas twins --domain D
   [--dryRun]` is tier 1 in `WRITE_COMMANDS`. The real run writes the strong links to `same_as.yaml` in one
   write, MERGEs the proposals, then rebuilds the touched keys once (`projection.rebuild_in_batches`). In
   `serve`, `chat-ui` and `admin-ui`, `catalogue/refresh.start_twin_checks()` runs the sweep daily (copying
   `start_topic_checks`), for every domain whose schema declares roles. Ingest does not run it.
5. **Readers fold members (decisions 3, 6, 7).** One fragment in `graph_query`:
   `canonical_of(var)` → `coalesce(head(COLLECT { MATCH ({var})-[:SAME_AS]->(c:Entity) RETURN c }), {var})`.
   Readers that **count** occasions take `DISTINCT canonical_of(e)` before counting, so a member never adds a
   row; dates and periods come from the canonical; the member's documents and chunks are added to the
   canonical's row (`members`, `member_doc_ids`). Readers that only point (`entity-resolve`,
   `entity-context`) keep their `same_as` field and gain `same_as_role: member|canonical`. A member whose
   canonical is outside the query's domain scope is shown as itself (its link is cross-scope).
6. **Unlinking.** `artmind sameas unlink --member KEY [--dryRun]` (tier 1) removes the member from its link
   group (the group goes when only the canonical is left) and rebuilds the two keys. The admin Curate pane
   shows link-mode groups with an Unlink button. Undoing an automatic link is this one command (decision 1).

### Review amendments (2026-12-12, after Tasks 5-7)

Tasks 9's docs state these:

- **Decided pairs stay decided.** `sameas unlink` records a `rejected` link proposal for the (canonical, member)
  pair; the sweep also reads every `rejected` and every `open` link proposal and drops those pairs before deciding.
  A rejected pair is never linked or proposed again; an open one waits for the user and is never auto-linked and
  never listed as new. The member may still be proposed to a different canonical.
- **Time rule, completed.** A member whose documents carry no date cannot be checked against the time rule, so it is
  proposed, never linked (`document_date_unknown`).
- **Strong needs a related name.** Shared who/where plus one equal value links only when name similarity is at least
  `PROPOSE_NAME` or at least two values are equal; otherwise it is a proposal.
- **Chains.** Within one sweep a pair whose member is a planned canonical (or whose canonical is a planned member) is
  skipped as "chain; resolves on the next sweep". A canonical that is itself a link member is refused with its own reason.
- **Where the daily sweep runs (decision 5).** `serve` and `admin-ui` only, never `chat-ui`. Each pass holds an exclusive
  non-blocking lock (`logs/twin-sweep.lock`; held elsewhere: skip the pass), skips a root swept less than 20 h ago
  (`logs/twin-last-swept.json`), checks the data model with `stamp_fresh=False`, and a running ingest worker stops the
  pass with a retry after 1 h.
- A key that does not parse as `name|CLASS|domain` is skipped and counted in `skipped`.

Task 8 review (2026-12-12), as built:

- **Link edges are marked.** Projection writes link-group edges as `SAME_AS {mode: 'link'}`
  (`_sync_same_as_links_batch`); `canonical_of`, `member_hidden`, `member_of` and `link_members` follow only that
  edge, so the older cross-domain `SAME_AS` of a merge group behaves exactly as before P7b (each entity its own row).
  Existing graphs hold no link edges yet, so no migration is needed; the first rebuild after a link is approved writes them.
- **Catalogue consistency.** `_TYPES_CYPHER`, `_CLASSES_CYPHER` and the `_LEVELS_CYPHER` entity and anchor counts hide
  members. `_NAMES_CYPHER` keeps them: a member is a resolvable name.
- **Chains and double canonicals.** A fold target is a link-edge target in scope and of the same class that has no
  outgoing in-scope link edge of its own (a chain's far end is not followed; the sweep already skips chains). A member
  with two canonicals folds into the lowest `_id` one only, everywhere: `happenings` rows and documents, mart
  happenings and mentions, insights `entity_evidence` (`member_of` pins the evidence to that one canonical).
- **Variable names.** The helpers bind `_sa_t` / `_sa_u` so they cannot shadow a variable of the host query (the mart
  mentions query binds a `DocChunk` `c`); `test_twins_readers.py` checks that no host query mentions `_sa_` outside a helper.
- **Mart rebuild.** A real `sameas unlink` and a real `sameas twins` run that links call `mart_hooks.build_after`
  for the touched domains, best-effort like `vault sync`; a dry run does not.
- **Deliberately unfolded readers.** `pattern1/2/8`, `entity-resolve`, `entity-context` and vector entity hits keep
  showing members: they serve identity and resolution, and `same_as_role` says which side a row is. Nothing in
  `vector_query.py` changes (its links come from `same_as_links`), and `mart/tables.py` is unchanged: `graph.mentions`
  already reports a member's observations under the canonical's key, so `assemble` joins them with no change.

## File structure

| File | Responsibility |
|---|---|
| Modify `artmind/same_as.py` | `mode: link` in the file; `load_link_groups`, `link_canonicals`; `save_groups(groups, link=)` |
| Modify `artmind/projection.py` | `_plan_groups(keys, groups, link_canonicals=)`; `rebuild`/`full_rebuild` pass them |
| Modify `artmind/sameas.py` | `identity_refusal(..., mode=)`; proposals carry `mode`; `approve_many` writes link groups; `unlink` |
| Create `artmind/twins.py` | `token_contains`, `name_similarity`, `load_candidates` (Cypher), `score`, `decide`, `sweep` |
| Modify `artmind/cli.py` | `sameas twins`, `sameas unlink` |
| Modify `artmind/cli_conventions.py` | the two commands in `WRITE_COMMANDS` (tier 1); effect kinds `same_as_link`, `same_as_unlink` |
| Modify `artmind/catalogue/refresh.py`, `artmind/server.py`, `artmind/webui/app.py` | daily `start_twin_checks` |
| Modify `artmind/graph_query.py` | `canonical_of`; `happenings`, `timeline`, `entity_listing`, `pattern7`; `same_as_role` |
| Modify `artmind/mart/graph.py`, `artmind/mart/tables.py` | happenings and mentions keyed by canonical |
| Modify `artmind/insights/projections.py` | `entity_evidence` folds members |
| Modify `artmind/catalogue/parts.py` | `_TYPES_CYPHER` counts canonicals; a linked undated member counts as dated |
| Modify `artmind/webui/curate_routes.py`, `artmind/webui/static/curate.js` | link groups listed, Unlink |
| Tests | `test/test_same_as_link_mode.py`, `test/test_twins.py`, `test/test_dry_run_sameas_twins.py`, `test/test_dry_run_sameas_unlink.py`, `test/test_twins_readers.py`, plus edits to `test/test_identity_gates.py`, `test/test_query_happenings.py`, `test/test_catalogue_bump_sites.py` |
| Docs | `CLAUDE.md` (canonicalize row's SAME_AS sentence; a `artmind/twins.py` row), `artmind/skills/artmind-curate/SKILL.md` + `references/`, `artmind/skills/artmind-query/SKILL.md`, roadmap |

All test text is invented: an incident "Acme Ledger outage", assessments "Security count of 40" /
"Ops count of 38", team "Security", system "Acme Ledger". Never copy text from a private vault.

---

### Task 1: Link-mode groups in `same_as.yaml`

**Files:** Modify `artmind/same_as.py`. Test: `test/test_same_as_link_mode.py`.

- [ ] **Step 1: Write the failing tests**

```python
# test/test_same_as_link_mode.py
from artmind import same_as

LINKED = """groups:
  - canonical: "security count of 40~2026-03-02|ASSESSMENT|ops"
    mode: link
    members: ["security count of 40~2026-03-02|ASSESSMENT|ops", "security count of 40#d-aaaaaaaaaa|ASSESSMENT|ops"]
  - canonical: "dana ortiz|PERSON|ops"
    members: ["dana ortiz|PERSON|ops", "d. ortiz|PERSON|ops"]
"""
C = ("security count of 40~2026-03-02", "ASSESSMENT", "ops")
M = ("security count of 40#d-aaaaaaaaaa", "ASSESSMENT", "ops")


def test_link_groups_are_read_alongside_merge_groups(tmp_path):
    path = tmp_path / "same_as.yaml"
    path.write_text(LINKED, encoding="utf-8")
    assert same_as.load_groups(path) == [[C, M], [("dana ortiz", "PERSON", "ops"), ("d. ortiz", "PERSON", "ops")]]
    assert same_as.load_link_groups(path) == [[C, M]]
    assert same_as.link_canonicals(path) == {C}


def test_save_round_trips_the_mode(tmp_path):
    path = tmp_path / "same_as.yaml"
    path.write_text(LINKED, encoding="utf-8")
    groups = same_as.load_groups(path)
    same_as.save_groups(groups, path, link=same_as.link_canonicals(path))
    assert same_as.load_link_groups(path) == [[C, M]]
    assert "mode: link" in path.read_text(encoding="utf-8")


def test_save_without_link_keeps_existing_link_modes(tmp_path):
    """Every existing caller passes no `link=`: the file's link modes must survive it."""
    path = tmp_path / "same_as.yaml"
    path.write_text(LINKED, encoding="utf-8")
    same_as.save_groups(same_as.load_groups(path), path)
    assert same_as.link_canonicals(path) == {C}


def test_an_unknown_mode_is_a_merge_group_with_a_warning(tmp_path, caplog):
    path = tmp_path / "same_as.yaml"
    path.write_text(LINKED.replace("mode: link", "mode: fold"), encoding="utf-8")
    assert same_as.link_canonicals(path) == set()
    assert same_as.load_groups(path)[0] == [C, M]
```

- [ ] **Step 2: Run them to see them fail** — `uv run --group dev pytest test/test_same_as_link_mode.py -v`
  (`AttributeError: load_link_groups`).

- [ ] **Step 3: Implement** in `artmind/same_as.py`:

```python
#: `mode:` of a same-as group. `merge` (absent) folds same-(class, domain) members into the canonical;
#: `link` keeps every member as its own Entity joined by SAME_AS (undated occasion twins, P7b).
GROUP_MODES = ("merge", "link")


def _raw_entries(text: str | None, source: str) -> list[dict]:
    if not text:
        return []
    try:
        raw = yaml.safe_load(text) or {}
    except Exception as e:
        logger.warning("same_as: could not parse {}: {}", source, e)
        return []
    return [e or {} for e in (raw.get("groups") or [])] if isinstance(raw, dict) else []


def link_canonicals(path: Path | None = None) -> set[tuple[str, str, str]]:
    """Canonicals of the groups whose `mode` is `link` (after `validate_groups`)."""
    return {g[0] for g in load_link_groups(path)}


def load_link_groups(path: Path | None = None) -> list[list[tuple[str, str, str]]]:
    target = path or SAME_AS_PATH
    try:
        text = target.read_text(encoding="utf-8") if target.exists() else ""
    except OSError:
        return []
    wanted = set()
    for entry in _raw_entries(text, str(target)):
        mode = entry.get("mode") or "merge"
        if mode not in GROUP_MODES:
            logger.warning("same_as: unknown mode {!r}; the group is treated as a merge", mode)
            continue
        if mode == "link" and entry.get("canonical"):
            if key := _parse_key(entry["canonical"]):
                wanted.add(key)
    return [g for g in parse_groups(text, source=str(target)) if g[0] in wanted]
```

and change `save_groups`:

```python
def save_groups(groups, path=None, *, link: set | None = None) -> None:
    """... `link`: canonicals whose group is written `mode: link`. None keeps the file's current link
    canonicals, so a caller that knows nothing of links never turns one into a merge."""
    target = path or SAME_AS_PATH
    link = link_canonicals(target) if link is None else set(link)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {"groups": [
        {"canonical": key_string(g[0]), **({"mode": "link"} if g[0] in link else {}),
         "members": [key_string(m) for m in g]}
        for g in groups]}
    target.write_text(yaml.safe_dump(payload, sort_keys=False, allow_unicode=True), encoding="utf-8")
```

- [ ] **Step 4: Run** `uv run --group dev pytest test/test_same_as_link_mode.py test/test_same_as.py -v` → PASS.
- [ ] **Step 5: Commit** `feat(same-as): link-mode groups in same_as.yaml`.

---

### Task 2: The projection links every member of a link group

**Files:** Modify `artmind/projection.py` (`_plan_groups`, `endpoint_units`, `merge_unit`, `rebuild`,
`full_rebuild`, `full_rebuild_batched`, `rebuild_in_batches`, `plan_rebuild`). Test: add to
`test/test_projection_group_rebuild.py`.

- [ ] **Step 1: Failing tests**

```python
def test_a_link_group_of_one_class_links_and_never_merges():
    from artmind.projection import _plan_groups, endpoint_units
    c = ("count of 40~2026-03-02", "ASSESSMENT", "ops")
    m = ("count of 40#d-aaaaaaaaaa", "ASSESSMENT", "ops")
    unit_of, members_of, links = _plan_groups({c, m}, [[c, m]], link_canonicals={c})
    assert unit_of == {} and members_of == {}
    assert links == [(m, c)]
    assert endpoint_units([[c, m]], link_canonicals={c}) == {}


def test_without_link_canonicals_the_same_group_merges_as_before():
    from artmind.projection import _plan_groups
    c = ("count of 40~2026-03-02", "ASSESSMENT", "ops")
    m = ("count of 40#d-aaaaaaaaaa", "ASSESSMENT", "ops")
    unit_of, members_of, links = _plan_groups({c, m}, [[c, m]])
    assert unit_of == {c: c, m: c} and links == []
```

Also one rebuild-level test with the file's `FakeTx`: a link group's rebuild sends
`MERGE (m)-[:SAME_AS]->(c)` with rows `[{"member": entity_id(m), "canonical": entity_id(c)}]`, and writes the
member's own Entity (assert an Entity MERGE ran for `entity_id(m)`).

- [ ] **Step 2: Run** and see them fail (unexpected keyword `link_canonicals`).
- [ ] **Step 3: Implement.** Add `link_canonicals: set | None = None` to `_plan_groups` and `endpoint_units`;
  in both, a group whose `group[0]` is in it puts every member in `links` (`_plan_groups`) and maps none
  (`endpoint_units`). `merge_unit` and every rebuild entry point take `link_canonicals` alongside
  `same_as_groups`; when `same_as_groups` is defaulted from `same_as.load_groups()`, default
  `link_canonicals` from `same_as.link_canonicals()` in the same place. `grep -n "load_groups()" artmind/`
  lists the call sites: each that passes groups into the projection also passes `link_canonicals`
  (including `ingest.py` near `groups_touching`, `vault_sync.py` where `same_as_groups_at` is read —
  add `same_as.link_canonicals_from_text(text)` for that path, sharing `_raw_entries`).
- [ ] **Step 4: Run** `uv run --group dev pytest test/test_projection_group_rebuild.py test/test_projection*.py test/test_vault_sync*.py -q` → PASS.
- [ ] **Step 5: Commit** `feat(projection): a link-mode same-as group links, never merges`.

---

### Task 3: Identity rule for link groups

**Files:** Modify `artmind/sameas.py` (`identity_refusal`), create `artmind/twins.py` with `token_contains`
only. Test: add to `test/test_identity_gates.py`.

- [ ] **Step 1: Failing tests** (use the file's `SCHEMA` with `ACTIVITY` an occasion class and its
  `schema(monkeypatch)` fixture):

```python
import pytest
from artmind.sameas import identity_refusal
from artmind.twins import token_contains

D = ("tennis~2024-03-30", "ACTIVITY", "pj")


@pytest.mark.parametrize("member", ["tennis#d-aaaaaaaaaa", "tennis~2024-03", "tennis~2024-Q1", "tennis~2024-H1", "tennis~2024"])
def test_link_accepts_undated_or_containing_member(schema, member):
    assert identity_refusal(D, [(member, "ACTIVITY", "pj")], mode="link") is None


@pytest.mark.parametrize("member,reason", [
    ("tennis~2024-04", "link member dated outside its canonical"),
    ("tennis~2024-03-30", "link member dated outside its canonical"),   # equal day: a merge, not a link
])
def test_link_refuses_other_dates(schema, member, reason):
    assert identity_refusal(D, [(member, "ACTIVITY", "pj")], mode="link") == f"identity:occasion ({reason})"


def test_link_needs_a_dated_canonical(schema):
    undated = ("tennis#d-bbbbbbbbbb", "ACTIVITY", "pj")
    assert identity_refusal(undated, [("tennis#d-aaaaaaaaaa", "ACTIVITY", "pj")], mode="link") == \
        "identity:occasion (link needs a dated canonical)"


def test_merge_mode_is_unchanged(schema):
    assert identity_refusal(D, [("tennis#d-aaaaaaaaaa", "ACTIVITY", "pj")]) == "identity:occasion (different dates)"


def test_token_contains():
    assert token_contains("2026-07", "2026-07-02") and token_contains("2026", "2026-Q3")
    assert token_contains("2026-Q3", "2026-08") and token_contains("2026-H2", "2026-Q4")
    assert not token_contains("2026-07", "2026-07") and not token_contains("2026-06", "2026-07-02")
    assert not token_contains("2026-07-02", "2026-07")
```

Also: a link across classes or across domain families → `"identity:occasion (link across classes)"`; a
category class in link mode → `"identity:category (EMOTION)"` (unchanged).

- [ ] **Step 2: Run** and see them fail.
- [ ] **Step 3: Implement** `token_contains(outer, inner)` in `artmind/twins.py`: map each token to its
  closed day interval (`YYYY` → Jan 1–Dec 31; `YYYY-Hn`, `YYYY-Qn`, `YYYY-MM` likewise; a day to itself) with
  `calendar.monthrange`, and return `outer_start <= inner_start and inner_end <= outer_end and outer != inner`.
  In `identity_refusal`, add `mode: str = "merge"`; for `mode == "link"` collect `(cls, family, token)` for
  canonical and members and apply design note 2's rules before the existing category/part checks return;
  `mode == "merge"` runs the existing code path untouched.
- [ ] **Step 4: Run** `uv run --group dev pytest test/test_identity_gates.py -v` → PASS.
- [ ] **Step 5: Commit** `feat(same-as): identity rule for undated and coarser twins in link mode`.

---

### Task 4: Proposals and approval carry the mode; `sameas unlink`

**Files:** Modify `artmind/sameas.py` (`propose`, `_plan_group`, `_plan_batch`, `approval_effect`,
`approve_many`, new `unlink`), `artmind/cli.py` (`sameas list` shows `mode`; `sameas unlink`),
`artmind/cli_conventions.py` (`"sameas unlink": 1`, effect kinds). Tests: `test/test_sameas.py`,
`test/test_dry_run_sameas_approve.py`, new `test/test_dry_run_sameas_unlink.py`.

- [ ] **Step 1: Failing tests**
  - `propose(session, C, [M], source="twins", mode="link")` sends `p.mode = $mode` with `mode == "link"` and a
    proposal id different from the merge proposal of the same keys (`proposal_id(canonical, members, mode)`
    adds `"::link"` to the hashed text only for link mode, so existing ids are unchanged).
  - `approve_many([pid])` on a link proposal calls `same_as.save_groups(groups, link={C, *existing})` and
    `approval_effect` reports `Change("same_as_link", 1, ...)` with summary "Link 1 entity to 1 canonical
    entity; …" (not "Merge").
  - `sameas unlink --member "<M key>" --dryRun` sends no write Cypher, writes no file, and returns an
    `effect` with `Change("same_as_unlink", 1, [{"member": ..., "canonical": ...}])`, `reversible: true`,
    `undo` naming `sameas twins` re-run or the `same_as.yaml` group. The real run saves the groups without the
    member (a group left with only its canonical is removed) and calls `projection.rebuild_in_batches` with
    `[M, C]`. A member in no link group is a `ClickException` (exit 1).
- [ ] **Step 2: Run** and see them fail.
- [ ] **Step 3: Implement** as the tests state. `_plan_group` passes `proposal.get("mode") or "merge"` to
  `identity_refusal`. `approve_many` computes `link = same_as.link_canonicals() | {canonicals of planned link
  proposals}` and passes it to `save_groups`; the rebuild after it then links (Task 2). Add
  `"same_as_link", "same_as_unlink"` to `EFFECT_KINDS`.
- [ ] **Step 4: Run** `uv run --group dev pytest test/test_sameas.py test/test_dry_run_sameas_approve.py test/test_dry_run_sameas_unlink.py test/test_cli_conventions.py -q` → PASS.
- [ ] **Step 5: Commit** `feat(same-as): link proposals, approval and sameas unlink`.

---

### Task 5: Candidates and decisions (`twins.py`)

**Files:** Modify `artmind/twins.py`. Test: `test/test_twins.py`.

- [ ] **Step 1: Failing tests** on pure functions with invented rows. A candidate row (from
  `load_candidates`) is
  `{"_id", "key", "name", "cls", "domain", "token", "valid_from", "doc_dates": [...], "who_where": [ids],
  "about": [ids], "props": {...}, "linked": bool}`.

```python
from artmind import twins

def row(_id, name, token, *, doc_dates=("2026-03-06",), who=(), props=None, valid_from=None):
    return {"_id": _id, "key": f"{name}{'~' + token if token else '#d-aaaaaaaaaa'}|ASSESSMENT|ops",
            "name": name, "cls": "ASSESSMENT", "domain": "ops", "token": token,
            "valid_from": valid_from or (token if token else None), "doc_dates": list(doc_dates),
            "who_where": list(who), "about": ["case"], "props": props or {}, "linked": False}

DATED_40 = row("c40", "security logs identify 40 affected customers", "2026-03-02", who=["sec"],
               props={"count": 40, "source_team": "Security"})
DATED_38 = row("c38", "ops finds 38 confirmed customers", "2026-03-04", who=["ops"],
               props={"count": 38, "source_team": "Ops"})


def test_shared_who_and_equal_values_link_automatically():
    undated = row("u40", "initial security count of affected customers", None, who=["sec"],
                  props={"count": 40, "source_team": "Security"})
    d = twins.decide(undated, [DATED_40, DATED_38])
    assert d.action == "link" and d.canonical["_id"] == "c40"
    assert d.evidence["who_where"] and d.evidence["values"] == 2 and d.evidence["values_differ"] == 0


def test_a_different_value_rules_a_candidate_out():
    undated = row("u", "security count", None, who=["sec"], props={"count": 41})
    assert twins.decide(undated, [DATED_40]).action == "none"


def test_an_exact_name_links_without_roles():
    a = row("u", "service disabled and logs preserved", None)
    b = row("c", "service disabled and logs preserved", "2026-03-02")
    assert twins.decide(a, [b]).action == "link"


def test_similar_name_without_roles_is_a_proposal():
    a = row("u", "removal of two failed download events from count", None)
    b = row("c", "two failed download events sent for validation", "2026-03-05")
    d = twins.decide(a, [b])
    assert d.action == "propose" and 0.3 <= d.evidence["name"] < 0.8


def test_a_twin_dated_after_the_mentioning_document_is_only_proposed():
    a = row("u", "service disabled and logs preserved", None, doc_dates=("2026-03-01",))
    b = row("c", "service disabled and logs preserved", "2026-03-02")
    d = twins.decide(a, [b])
    assert d.action == "propose" and d.evidence["after_document"] is True


def test_two_strong_candidates_make_one_proposal_not_a_link():
    a = row("u", "service disabled", None)
    b1 = row("c1", "service disabled", "2026-03-02")
    b2 = row("c2", "service disabled", "2026-03-05")
    d = twins.decide(a, [b1, b2])
    assert d.action == "propose" and d.ambiguous == 1


def test_a_coarser_member_only_matches_inside_its_token():
    a = row("u", "service disabled", "2026-03")
    inside, outside = row("c1", "service disabled", "2026-03-02"), row("c2", "service disabled", "2026-04-02")
    d = twins.decide(a, [inside, outside])
    assert d.action == "link" and d.canonical["_id"] == "c1"
```

- [ ] **Step 2: Run** and see them fail.
- [ ] **Step 3: Implement** `name_similarity`, `score(member, candidate) -> dict | None` (None when a
  required condition fails), and `decide(member, dated) -> Decision(action, canonical, evidence,
  ambiguous)`, with constants `STRONG_NAME = 0.8`, `PROPOSE_NAME = 0.3`, following design note 3 exactly.
  `Decision` is a frozen dataclass. A member whose token is not None and not containing a candidate's token
  makes that pair no candidate (use `token_contains`).
- [ ] **Step 4: Run** `uv run --group dev pytest test/test_twins.py -v` → PASS.
- [ ] **Step 5: Commit** `feat(twins): evidence and decisions for undated occasion twins`.

---

### Task 6: The sweep and `artmind sameas twins`

**Files:** Modify `artmind/twins.py` (`load_candidates`, `plan_sweep`, `sweep`), `artmind/cli.py`,
`artmind/cli_conventions.py` (`"sameas twins": 1`). Tests: `test/test_twins.py`,
`test/test_dry_run_sameas_twins.py`, `test/test_catalogue_bump_sites.py` (only if the sweep writes outside a
rebuild; the plan's real run rebuilds through `projection.rebuild_in_batches`, which bumps).

- [ ] **Step 1: Failing tests**
  - `load_candidates(session, domain, classes)` sends one read query with params
    `{"domains": [...], "classes": [...]}` that returns, per occasion Entity of those classes in the family,
    the row shape of Task 5 (`token` from `split_occasion` in Python, `doc_dates` =
    `collect(DISTINCT o._doc_valid_from)` over AGGREGATES, `who_where` = `COLLECT { MATCH (e)-[r:RELATES_TO]-(n)
    WHERE r.role IN ['who','where'] RETURN DISTINCT n._id }`, `about` likewise, `props` = the class's declared
    non-temporal keys read with `[k IN $props | [k, e[k]]]`, `linked` = `EXISTS { (e)-[:SAME_AS]-() }`). Assert
    on the Cypher text fragments and params with `test/_neo4j_recorder.Recorder`.
  - `plan_sweep(domain)` returns `{"links": [...], "proposals": [...], "ambiguous": n, "scanned": n,
    "classes": [...]}`; only classes with `identity: occasion` and roles declared are scanned; a schema without
    roles returns `classes: []` and a warning.
  - `sameas twins --domain ops --dryRun` sends no write Cypher, writes no `same_as.yaml`, and returns
    `dry_run: true` with an `effect` holding `Change("same_as_link", <automatic links>, [{member, canonical}])`
    and `Change("same_as_proposal", <proposals>, [...])` (add `"same_as_proposal"` to `EFFECT_KINDS`),
    `llm.calls == 0`, `reversible: true`, `undo: "artmind sameas unlink --member <key>"`,
    `travels: true`, `records: [same_as.yaml]`.
  - The real run: one `same_as.save_groups(groups, link=...)` call with the new link groups appended, one
    `sameas.propose(..., source="twins", mode="link")` per proposal, then one
    `projection.rebuild_in_batches(keys, groups)` over the linked keys. Stdout lists ids and counts, and the
    entity names (they are the user's own graph data, as `sameas list` shows them).
- [ ] **Step 2: Run** and see them fail.
- [ ] **Step 3: Implement.** Refuse (`ClickException`) while the ingest worker runs, as
  `ingest backfill-properties` does (find its check with `git grep -n "worker" artmind/backfill.py`).
  Every link goes through `identity_refusal(..., mode="link")` before it is written; a refusal is reported
  in `skipped` with its reason.
- [ ] **Step 4: Run** the new tests and `test/test_cli_conventions.py test/test_cli_guide.py` → PASS.
- [ ] **Step 5: Commit** `feat(twins): artmind sameas twins sweep with automatic links and proposals`.

---

### Task 7: Daily sweep in the servers

**Files:** Modify `artmind/catalogue/refresh.py` (`start_twin_checks`, `TWIN_CHECK_INTERVAL_S = 24*3600`,
first run after `TWIN_CHECK_FIRST_S = 600`), `artmind/server.py`, `artmind/webui/app.py`. Test:
`test/test_twins.py` (the loop calls `twins.sweep` for each domain whose schema declares roles; a failure is
logged, never raised; a second start returns False).

- [ ] Steps as above (test, fail, implement by copying `start_topic_checks`, pass, commit
  `feat(twins): daily twin sweep in serve, chat-ui and admin-ui`). The sweep is skipped while the data model
  is behind (`data_model.require_current` raising → log and skip).

---

### Task 8: Readers fold members into canonicals

**Files:** Modify `artmind/graph_query.py`, `artmind/mart/graph.py`, `artmind/mart/tables.py`,
`artmind/insights/projections.py`, `artmind/catalogue/parts.py`, `artmind/vector_query.py`. Test:
`test/test_twins_readers.py`, edits to `test/test_query_happenings.py`.

One reader per step, each test-first, each asserting on the Cypher sent:

- [ ] **8a `query happenings`.** The `found` set is mapped through `canonical_of(e)` and de-duplicated before
  `matched`; each row gains `members: n` and `member_doc_ids`; `undated` and `period_keys` count canonicals
  only; the `--from/--to` window applies to the canonical's date. The existing `SAME_AS` UNION branch stays
  (it is how a hit on a member's name reaches the canonical). Update `test_query_happenings.py`'s assertion
  that `domain_predicate("e")` appears exactly twice if the fragment adds one.
- [ ] **8b `graph timeline`.** `AND NOT EXISTS { MATCH (e)-[:SAME_AS]->(c:Entity) WHERE <domain_predicate("c")> }`
  hides a member whose canonical is in scope.
- [ ] **8c `entity_listing`, `pattern7`.** Same predicate on the counted entity; `total_entities` and
  `_rowsTotal` count canonicals.
- [ ] **8d mart.** `graph.happenings` skips members (`WHERE NOT (e)-[:SAME_AS]->(:Entity)` for occasion classes)
  and adds the members' `obs`, `chunks`, `docs` into the canonical's row (`OPTIONAL MATCH (m)-[:SAME_AS]->(e)`
  then `(m)-[:AGGREGATES]->(mo:Observation)`); `graph.mentions` reports a member's observations under the
  canonical's key, so `fact_mention.entity_key` joins.
- [ ] **8e insights `entity_evidence`.** A member row is dropped and its `days`/`docs` are added to its
  canonical's. Bump `DETECTORS_VERSION` (next refresh is full).
- [ ] **8f catalogue `_TYPES_CYPHER`.** Members are not counted; a canonical with linked members counts once.
  Bump `CATALOGUE_FORMAT`.
- [ ] **8g `entity-resolve` / `entity-context`.** `same_as_links` returns `same_as_role` per far node
  (`member` when the far node points at this one, `canonical` when this one points at it).
- [ ] Run `uv run --group dev pytest test/test_twins_readers.py test/test_query_happenings.py test/test_p6_happenings.py test/test_timeline_identity.py test/test_mart_graph.py test/test_same_as_links.py test/test_query_layer.py test/test_complete_counts.py -q`, then the full suite; regenerate plugin fixtures if a CLI JSON changed (`ARTMIND_REGEN_PLUGIN_FIXTURES=1`), run `just obsidian-plugin-test`.
- [ ] Commit per reader group: `feat(readers): happenings count a linked twin once`, and so on.

---

### Task 9: Curate pane, docs and the pilot

**Files:** `artmind/webui/curate_routes.py`, `artmind/webui/static/curate.js` (proposals show `mode`; link
groups listed with Unlink, `POST /api/curate/sameas/unlink {member, dry_run}` behind `data_model_gate`),
`CLAUDE.md`, `artmind/skills/artmind-curate/SKILL.md` and its same-as reference, `artmind/skills/artmind-query/SKILL.md`
(a happenings row's `members` / `member_doc_ids`), the roadmap.

- [x] **Route tests** first (`test/test_curate_routes*.py` pattern): unlink dry run returns the effect and writes
  nothing; text via `textContent` only in the JS.
- [x] **Docs:** CLAUDE.md canonicalize row: "`SAME_AS` is one edge member → canonical; a `mode: link` group in
  `same_as.yaml` keeps every member as its own Entity (undated occasion twins, `artmind/twins.py`)". New row
  for `artmind/twins.py` with the evidence rule, the command, the daily sweep and the readers' fold.
- [x] **Pilot on kgx_bank_d** (done 2026-12-12; results in the roadmap's P7b row) (pilot vault only, Neo4j :7701; branch code via `uv run --project <worktree>`;
  no LLM calls):
  1. `artmind sameas twins --domain banking.cases --dryRun` → expected (document dates: overview 07-02,
     timeline 07-05, complaint record 07-06): the complaint record's 120 and 118 link to the timeline's (by
     `who` + `count` + `source_team`); the overview's 120 links; the overview's "service disabled and logs
     preserved" links by exact name; the overview's 118 (timeline 07-04) and "removal of two failed-download
     events" (timeline 07-05) are dated after the overview's own
     date (07-02) is earlier, so they are **proposals**; "unresolved conflict between 120 and 118" has no
     candidate. So 4 links, 2 proposals.
  2. Run it for real; then `query happenings --domain banking.cases --match count` shows 2 assessment rows, not
     6, each with `members: 2`; `mart build` and `mart status` show 2 happening facts for the assessments.
  3. `sameas unlink --member <one key>` restores it; re-run the sweep.
  4. Record counts only in the roadmap's P7b row; tune `STRONG_NAME` / `PROPOSE_NAME` only if the pilot
     contradicts the expected list, and say why.
- [ ] **Full suite** (`uv run --group dev pytest test/ -q -p no:randomly`): nothing newly failing against the
  8496-pass baseline.
- [ ] Commit, push to `worktree-kg-extraction-review`.

---

## Self-review notes

- **Decisions covered:** link not merge (notes 1, 6; Tasks 1, 2, 4); evidence and auto/proposal with a sweep
  (notes 3, 4; Tasks 5-7); dates from the canonical, never copied (Task 8; no task writes a date to a member);
  coarser contains finer (Task 3 `token_contains`); document validity unchanged (no task touches
  `_doc_valid_*`); undated bucket until linked (readers fold only through `SAME_AS`); readers follow
  `SAME_AS` (Task 8); P7b before P8 (this plan depends only on P6's role readers).
- **Risk:** `save_groups` is called by existing curation paths (approve, unmerge, vault tools); the
  `link=None` default keeps the file's link modes (Task 1 test), so none of them can silently turn a link into
  a merge. `vault sync` reads groups from git text: Task 2 adds the text variant of `link_canonicals`.
- **Time rule (decided 2026-12-12).** A twin dated after the mentioning document is proposed, never linked
  automatically: kgx_bank_d's overview header (07-02) is older than what it reports (07-04, 07-05), so a hard
  block would miss true twins, while a later same-name happening must not link unreviewed.
- **Not in P7b:** joining two **dated** occasions with different dates (refused, as today); name classes
  (alias identity covers them); an LLM judge for doubtful twins (proposals go to people).
