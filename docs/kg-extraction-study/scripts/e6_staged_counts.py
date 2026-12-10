"""Per-vault staged counts: relations by predicate, by (src class, pred, tgt class) shape, entity
classes, endpoint kind. Counts and names of predicates/classes only. argv: vault... ; writes json."""
import json, sys, collections
from pathlib import Path

out = {}
for vault in sys.argv[1:]:
    kg = Path(vault).expanduser() / ".artmind/data/kg"
    preds = collections.Counter(); shapes = collections.Counter(); ecls = collections.Counter()
    ent_obs = 0; docs = 0; chunks = 0; ef = 0; unresolved = 0
    for d in kg.glob("*/*"):
        if not (d / "relationships.json").exists():
            continue
        docs += 1
        obs = json.loads((d / "observations.json").read_text())
        rels = json.loads((d / "relationships.json").read_text())
        try:
            chunks += len(json.loads((d / "chunks.json").read_text()))
        except Exception:
            pass
        cls_of = {}
        by_name = {}
        for o in obs:
            ent_obs += 1
            ecls[o.get("entity_class")] += 1
            for n in [o.get("name"), o.get("canonical_name"), *(o.get("aliases") or [])]:
                if n:
                    by_name.setdefault((o.get("chunk_id"), str(n).casefold()), o.get("entity_class"))
                    by_name.setdefault((None, str(n).casefold()), o.get("entity_class"))
        for r in rels:
            if r.get("rel_type") == "EXTRACTED_FROM":
                n = str(r.get("source_name")).casefold()
                cls_of[r["source_id"]] = by_name.get((r.get("chunk_id"), n)) or by_name.get((None, n))
        for r in rels:
            t = r.get("rel_type")
            if t == "EXTRACTED_FROM":
                ef += 1
                continue
            preds[t] += 1
            a, b = cls_of.get(r.get("source_id")), cls_of.get(r.get("target_id"))
            if a is None or b is None:
                unresolved += 1
            shapes[f"{a}|{t}|{b}"] += 1
    out[vault] = dict(docs=docs, chunks=chunks, observations=ent_obs, relations=sum(preds.values()),
                      extracted_from=ef, unresolved_endpoint=unresolved, preds=dict(preds.most_common()),
                      shapes=dict(shapes.most_common()), classes=dict(ecls.most_common()))
    print(vault, docs, chunks, ent_obs, sum(preds.values()), ef, unresolved)
Path(sys.argv[0]).with_name("staged_counts.json").write_text(json.dumps(out, indent=1))
