"""Per-chunk closed-task answers from llm_calls.log: chunk length, candidates, mentions, facts,
occasions, answer length; and the open arm's relation count per chunk length bin. Counts only.
argv: closed_vault open_vault"""
import json, re, sys, collections, statistics
from pathlib import Path

vb, va = (Path(x).expanduser() for x in sys.argv[1:3])
log = (vb / ".artmind/logs/llm_calls.log").read_text(encoding="utf-8", errors="replace")
blocks = re.split(r"\n=+\n# \d{4}-\d\d-\d\dT[\d:.]+ +\|  TYPE: chat[^\n]*\n=+\n", log)
pairs = {}
for b in blocks:
    if "# === PROMPT ===\nYou link mentions" not in b:
        continue
    pr, _, resp = b.partition("# === RESPONSE ===\n")
    text = pr.split("TEXT:\n<<<\n", 1)[1].rsplit("\n>>>\n", 1)[0]
    pairs[text] = (pr, resp.strip())
rows = []
for text, (pr, resp) in pairs.items():
    m = re.search(r"\{.*\}", resp, re.S)
    raw = json.loads(m.group(0)) if m else {}
    ncand = len(re.findall(r"^  C\d+ ", pr, re.M))
    rows.append(dict(chars=len(text), cand=ncand, ment=len(raw.get("mentions") or []), facts=len(raw.get("facts") or []),
                     occ=len(raw.get("occasions") or []), ans=len(resp)))
bins = [0, 1500, 3000, 4500, 6000, 10**9]
def b_of(n):
    for i in range(len(bins) - 1):
        if bins[i] <= n < bins[i + 1]:
            return f"{bins[i]}-{bins[i+1] if bins[i+1] < 10**9 else ''}"
agg = collections.defaultdict(lambda: collections.Counter())
for r in rows:
    k = b_of(r["chars"]); agg[k]["chunks"] += 1
    for f in ("ment", "facts", "occ", "cand"):
        agg[k][f] += r[f]
print("closed: chunks", len(rows), "zero-fact chunks", sum(r["facts"] == 0 for r in rows),
      "zero-fact with >=2 mentions", sum(r["facts"] == 0 and r["ment"] >= 2 for r in rows),
      "chunks at candidate cap 60", sum(r["cand"] >= 60 for r in rows),
      "max answer chars", max(r["ans"] for r in rows), "median answer chars", statistics.median(r["ans"] for r in rows))
print("facts per mention", round(sum(r["facts"] for r in rows) / max(1, sum(r["ment"] for r in rows)), 3))
# open arm relations per chunk, by chunk length
ac = collections.defaultdict(lambda: collections.Counter())
for d in (va / ".artmind/data/kg").glob("*/*"):
    if not (d / "chunks.json").exists():
        continue
    chunks = json.loads((d / "chunks.json").read_text())
    rels = json.loads((d / "relationships.json").read_text())
    per = collections.Counter(r["chunk_id"] for r in rels if r["rel_type"] != "EXTRACTED_FROM")
    ents = collections.Counter(r["chunk_id"] for r in rels if r["rel_type"] == "EXTRACTED_FROM")
    for c in chunks:
        cid = c.get("chunk_id") or c.get("id")
        k = b_of(len(c.get("text") or c.get("content") or ""))
        ac[k]["chunks"] += 1; ac[k]["rels"] += per.get(cid, 0); ac[k]["ents"] += ents.get(cid, 0)
print(f"{'chars':12s} | closed: chunks mentions facts occ cand/chunk | open: chunks entities rels")
for k in sorted(set(agg) | set(ac), key=lambda s: int(s.split('-')[0])):
    g, o = agg[k], ac[k]
    print(f"{k:12s} | {g['chunks']:5d} {g['ment']:6d} {g['facts']:5d} {g['occ']:4d} {g['cand']/max(1,g['chunks']):5.1f} | {o['chunks']:5d} {o['ents']:6d} {o['rels']:5d}")
