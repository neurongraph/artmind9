"""Per-run recall, paired bootstrap over chunks for V2 - V1, and recall by chunk length. argv as analyse.py."""
import json, sys, random, collections, runpy
from pathlib import Path
sys.argv = sys.argv[:4]
import io, contextlib
with contextlib.redirect_stdout(io.StringIO()):
    g = runpy.run_path(str(Path(__file__).parent / "analyse.py"), run_name="analyse")
by_var, jobs, recall = g["by_var"], g["jobs"], g["recall"]

per = collections.defaultdict(dict)  # (var, run) -> cid -> Counter
for var in ("v1", "v2", "a0"):
    for (cid, run), (ents, edges) in by_var[var]["_rep"].items():
        per[(var, run)][cid] = recall(jobs[cid], ents, edges)
for k, d in sorted(per.items()):
    s = sum(d.values(), collections.Counter())
    print(k, "recall", round(s["related"] / s["both_in"], 3), "same_name", round(s["same_name"] / s["both_in"], 3))

cids = sorted(jobs)


def rec(var, sample, key="related"):
    s = collections.Counter()
    for cid in sample:
        for run in (0, 1):
            if cid in per[(var, run)]:
                s += per[(var, run)][cid]
    return s[key] / max(s["both_in"], 1)


rng = random.Random(1)
for key in ("related", "same_name"):
    diffs = []
    for _ in range(2000):
        smp = [rng.choice(cids) for _ in cids]
        diffs.append(rec("v2", smp, key) - rec("v1", smp, key))
    diffs.sort()
    print(key, "V2-V1", round(rec("v2", cids, key) - rec("v1", cids, key), 3), "95% CI", round(diffs[50], 3), round(diffs[1949], 3))

med = sorted(len(jobs[c]["text"]) for c in cids)[len(cids) // 2]
for name, grp in (("short", [c for c in cids if len(jobs[c]["text"]) < med]), ("long", [c for c in cids if len(jobs[c]["text"]) >= med])):
    print(name, "chunks", len(grp), "median chars split", med, {v: round(rec(v, grp), 3) for v in ("v1", "v2", "a0")},
          "rels/chunk", {v: round(sum(len(by_var[v]["_rep"][(c, r)][1]) for c in grp for r in (0, 1) if (c, r) in by_var[v]["_rep"])
                                  / sum(1 for c in grp for r in (0, 1) if (c, r) in by_var[v]["_rep"]), 1) for v in ("v1", "v2")})
# chunks where v1 wrote no relationship between mentions at all
for v in ("v1", "v2"):
    z = sum(1 for (c, r), (e, ed) in by_var[v]["_rep"].items() if not [x for x in ed if not x["role"]] and sum(1 for y in e if not y.get("occasion")) >= 2)
    print(v, "chunk-runs with >=2 mentions and no mention-mention relationship", z)
