"""Sample chunks and build the arm-A reference. argv: corpus (bank|brain) out.json. Env N (30), SEED (7)."""
import json, os, random, sys, collections
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from closed_task_copy import norm

corpus, out = sys.argv[1], Path(sys.argv[2])
N, rng = int(os.environ.get("N", 30)), random.Random(int(os.environ.get("SEED", 7)))
V = Path.home() / "artmind_vaults" / ("kgx_bank_a" if corpus == "bank" else "kgx_brain_a") / ".artmind"

per = collections.defaultdict(list)
for cf in sorted(V.glob("data/kg/*/*/chunks.json")):
    folder = cf.parent
    chunks = json.loads(cf.read_text())
    rels = [r for r in json.loads((folder / "relationships.json").read_text()) if r["rel_type"] != "EXTRACTED_FROM"]
    obs = json.loads((folder / "observations.json").read_text())
    dc = folder / "document_context.json"
    summary = json.loads(dc.read_text()).get("summary") if dc.exists() else ""
    for i, ch in enumerate(chunks, 1):
        cr = [r for r in rels if r.get("chunk_id") == ch["id"]]
        if not cr:
            continue
        per[folder.parent.name].append({"folder": str(folder), "domain": folder.parent.name, "chunk": ch, "seq": i,
                                        "count": len(chunks), "summary": summary, "rels": cr,
                                        "obs": [o for o in obs if o.get("chunk_id") == ch["id"]], "all_obs": obs})
picked, doms = [], sorted(per)
for d in doms:
    rng.shuffle(per[d])
while len(picked) < N and any(per.values()):
    for d in doms:
        if per[d] and len(picked) < N:
            picked.append(per[d].pop())

jobs = []
for p in picked:
    ch = p["chunk"]
    byname = {}
    for o in p["all_obs"]:
        f = {norm(x) for x in [o.get("name"), o.get("canonical_name"), *(o.get("aliases") or [])] if x}
        for x in f:
            byname.setdefault(x, set()).update(f)
    hp = ch.get("header_path")
    hp = " > ".join(hp) if isinstance(hp, list) else (hp or "")
    ctx = f"Document: {ch.get('name') or ''}\nYou are in: {hp or '(top)'} (chunk {p['seq']} of {p['count']})"
    if p["summary"]:
        ctx += f"\nSummary: {p['summary']}"
    jobs.append({
        "domain": p["domain"], "folder": p["folder"], "chunk_id": ch["id"], "text": ch["text"], "ctx": ctx,
        "a_entities": [{"name": o["name"], "entity_class": o["entity_class"],
                        "forms": sorted({norm(x) for x in [o.get("name"), o.get("canonical_name"), *(o.get("aliases") or [])] if x})}
                       for o in p["obs"]],
        "a_rels": [{"s": sorted(byname.get(norm(r["source_name"]), {norm(r["source_name"])})),
                    "t": sorted(byname.get(norm(r["target_name"]), {norm(r["target_name"])})),
                    "rel": r["rel_type"]} for r in p["rels"]],
    })
out.write_text(json.dumps(jobs))
print(corpus, "chunks", len(jobs), "domains", collections.Counter(j["domain"] for j in jobs).most_common(),
      "A rels", sum(len(j["a_rels"]) for j in jobs), "A ents", sum(len(j["a_entities"]) for j in jobs),
      "chars", sum(len(j["text"]) for j in jobs))
