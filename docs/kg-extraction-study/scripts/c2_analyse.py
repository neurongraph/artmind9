"""Metrics for note 17. argv: corpus jobs.json results.json ; run from the vault folder with C2_VOCAB set.
Counts only."""
import json, sys, collections, statistics
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import lib
from artmind.temporal import load_schema

corpus, jobs = sys.argv[1], {j["chunk_id"]: j for j in json.loads(Path(sys.argv[2]).read_text())}
R = json.loads(Path(sys.argv[3]).read_text())
SD = Path.cwd() / ".artmind/domains/schemas"
v = lib.vocab()
labels = v.get("labels") or {}
PRICE_IN, PRICE_OUT = 1.0, 5.0  # $/Mtok, assumed Haiku-class price (as note 14)
_si = {}


def si_for(d):
    if d not in _si:
        _si[d] = lib.schema_info(load_schema(d, schemas_dir=SD))
    return _si[d]


def replay(res):
    """-> entities, edges, drops (Counter)."""
    job = jobs[res["chunk_id"]]
    si = si_for(job["domain"])
    drops = collections.Counter()
    var = res["variant"]
    if var == "a0":
        ents = [{"id": f"e{i}", "key": f"{e['entity_class']}:{lib.norm(e['name'])}", "forms": set(e["forms"]), **{k: e[k] for k in ("name", "entity_class")}}
                for i, e in enumerate(job["a_entities"], 1)]
        by = {e["id"]: e for e in ents}
        raw = res["calls"][0]["raw"]
        if not isinstance(raw, list):
            drops["unparsed"] += 1
            return ents, [], drops
        return ents, lib.dedupe(lib.validate_rels(raw, by.get, job["text"], si, drops, "source_id", "target_id", "rel_type")), drops
    cands = lib.ct._candidates(job["text"], v, set(si["types"]))
    c1 = res["calls"][0]["raw"]
    if not isinstance(c1, dict):
        drops["unparsed"] += 1
        c1 = {}
    ents, by_m, edges = lib.validate_linking(c1, job["text"], si, cands, labels, drops)
    if var == "v1":
        def look(x):
            if isinstance(x, str) and x.isdigit():
                x = int(x)
            return by_m.get(x)
        edges += lib.validate_rels(c1.get("relationships"), look, job["text"], si, drops)
    else:
        raw = res["calls"][1]["raw"]
        if not isinstance(raw, list):
            drops["unparsed"] += 1
            raw = []
        by = {e["id"]: e for e in ents}
        edges += lib.validate_rels(raw, by.get, job["text"], si, drops, "source_id", "target_id", "rel_type")
    return ents, lib.dedupe(edges), drops


def recall(job, ents, edges):
    """note 13: A relations whose two endpoints (forms) both occur among the variant's entities; of those, how many
    the variant relates (any name), and with the same name."""
    forms = set().union(*[e["forms"] for e in ents]) if ents else set()
    pairs, named = set(), set()
    for e in edges:
        for x in e["s"]["forms"]:
            for y in e["t"]["forms"]:
                pairs.add(frozenset((x, y)))
                named.add((frozenset((x, y)), e["rel"].casefold()))
    c = collections.Counter()
    for r in job["a_rels"]:
        c["a_rels"] += 1
        s, t = set(r["s"]), set(r["t"])
        if s & forms and t & forms:
            c["both_in"] += 1
            if any(frozenset((x, y)) in pairs for x in s for y in t):
                c["related"] += 1
            if any((frozenset((x, y)), r["rel"].casefold()) in named for x in s for y in t):
                c["same_name"] += 1
    return c


def relset(edges, pair_only=False):
    return {(frozenset((e["s"]["key"], e["t"]["key"])),) if pair_only else (e["s"]["key"], e["t"]["key"], e["rel"]) for e in edges}


def jacc(a, b):
    return len(a & b) / len(a | b) if a | b else 1.0


by_var = collections.defaultdict(dict)
for res in R["results"]:
    by_var[res["variant"]][(res["chunk_id"], res["run"])] = res

summary = {}
for var, rs in sorted(by_var.items()):
    S = collections.Counter()
    drops = collections.Counter()
    secs, outc = [], []
    rep = {}
    for (cid, run), res in rs.items():
        ents, edges, d = replay(res)
        rep[(cid, run)] = (ents, edges)
        drops += d
        S["chunks"] += 1
        S["entities"] += sum(1 for e in ents if not e.get("occasion"))
        S["occasions"] += sum(1 for e in ents if e.get("occasion"))
        S["rels"] += len(edges)
        S["occ_edges"] += sum(1 for e in edges if e["role"])
        S["inferred"] += sum(1 for e in edges if e["derivation"] == "inferred")
        S += recall(jobs[cid], ents, edges)
        secs.append(res["secs"])
        for c in res["calls"]:
            S["in_chars"] += c["in_chars"]
            S["out_chars"] += c["out_chars"]
            S["calls"] += 1
            S["truncated"] += c["truncated"]
            S["errors"] += bool(c["err"])
            outc.append(c["out_chars"])
    runs = sorted({r for _, r in rs})
    agree = {}
    if len(runs) >= 2:
        a = {cid: rep[(cid, runs[0])] for cid, r in rs if r == runs[0]}
        b = {cid: rep[(cid, runs[1])] for cid, r in rs if r == runs[1]}
        A_, B_, Ap, Bp = set(), set(), set(), set()
        for cid in a.keys() & b.keys():
            A_ |= {(cid,) + x for x in relset(a[cid][1])}
            B_ |= {(cid,) + x for x in relset(b[cid][1])}
            Ap |= {(cid,) + x for x in relset(a[cid][1], True)}
            Bp |= {(cid,) + x for x in relset(b[cid][1], True)}
        ea = {(cid, e["key"]) for cid in a for e in a[cid][0]}
        eb = {(cid, e["key"]) for cid in b for e in b[cid][0]}
        agree = {"rel_jaccard": round(jacc(A_, B_), 3), "pair_jaccard": round(jacc(Ap, Bp), 3),
                 "entity_jaccard": round(jacc(ea, eb), 3)}
    n = S["chunks"]
    summary[var] = {
        "runs": len(runs), "chunks_x_runs": n, "calls": S["calls"],
        "entities_per_chunk": round(S["entities"] / n, 1), "occasions_per_chunk": round(S["occasions"] / n, 2),
        "rels_per_chunk": round(S["rels"] / n, 1), "occ_edges_per_chunk": round(S["occ_edges"] / n, 1),
        "inferred_share": round(S["inferred"] / max(S["rels"], 1), 3),
        "A_rels_per_chunk": round(S["a_rels"] / n, 1),
        "endpoint_matched": f"{S['related']}/{S['both_in']}", "recall": round(S["related"] / max(S["both_in"], 1), 3),
        "recall_same_name": round(S["same_name"] / max(S["both_in"], 1), 3),
        "A_rels_with_both_endpoints": round(S["both_in"] / max(S["a_rels"], 1), 3),
        "A_rels_recovered_overall": round(S["related"] / max(S["a_rels"], 1), 3),
        "secs_per_chunk_median": statistics.median(secs), "secs_p90": sorted(secs)[int(0.9 * (len(secs) - 1))],
        "out_chars_per_chunk": round(S["out_chars"] / n), "max_call_out_chars": max(outc),
        "in_chars_per_chunk": round(S["in_chars"] / n), "truncated": S["truncated"], "errors": S["errors"],
        "est_cost_per_chunk_usd": round((S["in_chars"] / 4 * PRICE_IN + S["out_chars"] / 4 * PRICE_OUT) / 1e6 / n, 4),
        "drops": dict(drops.most_common()), **agree,
    }
    by_var[var]["_rep"] = rep

# cross: one call vs two calls on each other's relations (same run index), endpoint-matched on entity keys
if "v1" in by_var and "v2" in by_var:
    cross = collections.Counter()
    r1, r2 = by_var["v1"]["_rep"], by_var["v2"]["_rep"]
    for k in r1.keys() & r2.keys():
        for (src, dst, tag) in ((r2[k], r1[k], "v2_in_v1"), (r1[k], r2[k], "v1_in_v2")):
            keys = {e["key"] for e in dst[0]}
            pairs = relset(dst[1], True)
            for e in src[1]:
                if e["s"]["key"] in keys and e["t"]["key"] in keys:
                    cross[tag + "_both"] += 1
                    cross[tag + "_rel"] += (frozenset((e["s"]["key"], e["t"]["key"])),) in pairs
    summary["cross"] = {t: f"{cross[t + '_rel']}/{cross[t + '_both']} = {cross[t + '_rel'] / max(cross[t + '_both'], 1):.3f}"
                        for t in ("v2_in_v1", "v1_in_v2")}
print(json.dumps({"corpus": corpus, "model": R["model"], **summary}, indent=1, default=str))
