"""Share of arm-A relations whose predicate is declared for its (subject class, object class)
pair in the vault's schema of that domain, and endpoint-matched recall of the closed arm:
of A relations whose two endpoint names (normalised, incl. aliases) both occur in the closed
arm's staging for the same document folder, how many have any closed-arm relation between the
same two names. argv: vaultA vaultB. Counts only."""
import json, re, sys, collections
from pathlib import Path
import yaml

sys.path.insert(0, "/Users/surjitdas/projects/artmind9/.claude/worktrees/kg-extraction-review")
from artmind.prompt_builder import relationship_pairs  # noqa: E402

A, B = (Path(x).expanduser() for x in sys.argv[1:3])


def norm(s):
    s = re.sub(r"[’']s\b", "", str(s or ""))
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s&-]", " ", s)).strip().casefold()


def allowed_for(vault, domain):
    f = vault / f".artmind/domains/schemas/{domain}_schema.yaml"
    s = yaml.safe_load(f.read_text())
    al = collections.defaultdict(set)
    for a, b, rs in relationship_pairs(s.get("entity_types") or {}):
        for r in rs:
            al[(a, b)].add(re.split(r"\s*\(", str(r))[0].strip())
    return al


def load(vault, d):
    obs = json.loads((d / "observations.json").read_text())
    rels = json.loads((d / "relationships.json").read_text())
    cls, forms = {}, {}
    byname = {}
    for o in obs:
        for n in [o.get("name"), o.get("canonical_name"), *(o.get("aliases") or [])]:
            if n:
                byname.setdefault(norm(n), o)
    for r in rels:
        if r["rel_type"] == "EXTRACTED_FROM":
            o = byname.get(norm(r["source_name"]))
            if o:
                cls[r["source_id"]] = o["entity_class"]
                forms[r["source_id"]] = {norm(x) for x in [o.get("name"), o.get("canonical_name"), *(o.get("aliases") or [])] if x}
    return obs, [r for r in rels if r["rel_type"] != "EXTRACTED_FROM"], cls, forms


C = collections.Counter()
for da in sorted((A / ".artmind/data/kg").glob("*/*")):
    if not (da / "relationships.json").exists():
        continue
    domain = da.parent.name
    al = allowed_for(A, domain)
    _, ra, ca, fa = load(A, da)
    db = B / ".artmind/data/kg" / domain / da.name
    has_b = (db / "relationships.json").exists()
    if has_b:
        ob, rb, cb, fb = load(B, db)
        bforms = set()
        for o in ob:
            bforms |= {norm(x) for x in [o.get("name"), o.get("canonical_name"), *(o.get("aliases") or [])] if x}
        bpairs = set()
        for r in rb:
            for x in fb.get(r["source_id"], {norm(r["source_name"])}):
                for y in fb.get(r["target_id"], {norm(r["target_name"])}):
                    bpairs.add(frozenset((x, y)))
    for r in ra:
        C["a_rels"] += 1
        a, b = ca.get(r["source_id"]), ca.get(r["target_id"])
        p = r["rel_type"]
        if p in al.get((a, b), ()):
            C["declared_for_pair"] += 1
        elif p in al.get((b, a), ()):
            C["declared_reversed"] += 1
        elif any(p in v for v in al.values()):
            C["declared_other_pair"] += 1
        else:
            C["undeclared"] += 1
        if not has_b:
            C["b_doc_missing"] += 1
            continue
        sa = fa.get(r["source_id"], {norm(r["source_name"])})
        ta = fa.get(r["target_id"], {norm(r["target_name"])})
        s_in, t_in = bool(sa & bforms), bool(ta & bforms)
        if s_in and t_in:
            C["both_endpoints_in_B"] += 1
            if any(frozenset((x, y)) in bpairs for x in sa for y in ta):
                C["both_in_B_and_B_relates_them"] += 1
        elif s_in or t_in:
            C["one_endpoint_in_B"] += 1
        else:
            C["no_endpoint_in_B"] += 1
for k, v in sorted(C.items()):
    print(f"{k:35s} {v}")
