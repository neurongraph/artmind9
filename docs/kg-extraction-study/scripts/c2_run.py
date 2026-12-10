"""Run variants. argv: corpus (bank|brain) jobs.json out.json variants (v1,v2,a0) ; env RUNS (2), WORKERS (8).
Run from the vault folder with env -u ANTHROPIC_BASE_URL ARTMIND_NO_PROXY=1 C2_VOCAB=<vocab json>."""
import json, os, sys, time, uuid, collections
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import lib
from artmind.extraction import call_llm, parse_json_response
from artmind.temporal import load_schema
from utils.functions import load_env, resolve_llm_model

corpus, jobs_f, out = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
variants = sys.argv[4].split(",")
RUNS, WORKERS = int(os.environ.get("RUNS", 2)), int(os.environ.get("WORKERS", 8))
model = resolve_llm_model(load_env())
jobs = json.loads(jobs_f.read_text())
SD = Path.cwd() / ".artmind/domains/schemas"
v = lib.vocab()
labels = v.get("labels") or {}
_si = {}


def si_for(d):
    if d not in _si:
        _si[d] = lib.schema_info(load_schema(d, schemas_dir=SD))
    return _si[d]


def call(prompt, kind):
    t0, err, txt, parsed = time.time(), None, "", None
    for _ in range(2):
        try:
            txt = call_llm(model, prompt + f"\n\n(request {uuid.uuid4().hex})", call_type=f"c2_{kind}", timeout=600, max_retries=2)
            parsed = parse_json_response(txt)
            err = None
            break
        except Exception as e:  # noqa: BLE001
            err = repr(e)[:300]
    return {"secs": round(time.time() - t0, 1), "in_chars": len(prompt), "out_chars": len(txt or ""),
            "truncated": type(txt).__name__ == "TruncatedText", "err": err, "raw": parsed, "text": txt}


def cands_for(job, si):
    return lib.ct._candidates(job["text"], v, set(si["types"]))


def run(job, variant, r):
    si = si_for(job["domain"])
    cands = cands_for(job, si)
    res = {"variant": variant, "run": r, "chunk_id": job["chunk_id"], "calls": []}
    t0 = time.time()
    if variant == "v1":
        res["calls"].append(call(lib.linking_prompt(job["text"], job["ctx"], si, cands, labels, True), "v1"))
    elif variant == "v2":
        c1 = call(lib.linking_prompt(job["text"], job["ctx"], si, cands, labels, False), "v2_link")
        res["calls"].append(c1)
        ents, _, _ = lib.validate_linking(c1["raw"] if isinstance(c1["raw"], dict) else {}, job["text"], si, cands,
                                          labels, collections.Counter())
        res["calls"].append(call(lib.relationships_prompt(job["text"], job["ctx"], si, ents), "v2_rels"))
    elif variant == "a0":
        ents = [{"id": f"e{i}", **e} for i, e in enumerate(job["a_entities"], 1)]
        res["calls"].append(call(lib.relationships_prompt(job["text"], job["ctx"], si, ents), "a0_rels"))
    res["secs"] = round(time.time() - t0, 1)
    return res


tasks = [(j, var, r) for var in variants for r in range(RUNS if var != "a0" else 1) for j in jobs]
with ThreadPoolExecutor(WORKERS) as ex:
    results = list(ex.map(lambda a: run(*a), tasks))
prev = json.loads(out.read_text()) if out.exists() else {"results": []}
keep = [x for x in prev["results"] if x["variant"] not in variants]
out.write_text(json.dumps({"model": model, "corpus": corpus, "results": keep + results}, default=str))
print(corpus, model, collections.Counter((x["variant"], x["run"]) for x in results),
      "errors", sum(1 for x in results for c in x["calls"] if c["err"]))
