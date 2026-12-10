"""Dense and hybrid (BM25 + RRF, as app.retrieval.search) retrieval of each local embedding model on the same
chunks and questions. Ranking is within the question's course, as the chat searches one course."""
import json, math, os, re, sys, time
from pathlib import Path
import numpy as np
from rank_bm25 import BM25Okapi

# Course text and vectors stay out of the repository: they are written to BENCH_DIR.
HERE = Path(os.environ["BENCH_DIR"])
data = json.load(open(HERE / "corpus_old.json"))
chunks, qs = data["chunks"], [q for q in data["questions"] if q["gold"] is not None]
TOKEN = re.compile(r"\w+", re.UNICODE)
tok = lambda t: TOKEN.findall(t.lower())
courses = sorted({c["course"] for c in chunks})
members = {k: [i for i, c in enumerate(chunks) if c["course"] == k] for k in courses}
bm25 = {k: BM25Okapi([tok(chunks[i]["content"]) for i in members[k]]) for k in courses}

def segment(texts):
    from pyvi import ViTokenizer
    return [ViTokenizer.tokenize(t) for t in texts]

MODELS = {
  "qwen3-0.6b":        dict(id="Qwen/Qwen3-Embedding-0.6B"),
  "qwen3-0.6b+prompt": dict(id="Qwen/Qwen3-Embedding-0.6B", query_prompt_name="query"),
  "bge-m3":            dict(id="BAAI/bge-m3"),
  "aiteamvn-vi":       dict(id="AITeamVN/Vietnamese_Embedding"),
  "dangvantuan-vi":    dict(id="dangvantuan/vietnamese-embedding", segment=True),
  "bkai-bi-encoder":   dict(id="bkai-foundation-models/vietnamese-bi-encoder", segment=True),
  "vietnamese-sbert":  dict(id="keepitreal/vietnamese-sbert"),
  "me5-base":          dict(id="intfloat/multilingual-e5-base", q="query: ", d="passage: "),
}

def embed(name):
    cache = HERE / f"emb-{name}.npz"
    if cache.exists():
        z = np.load(cache); return z["d"], z["q"], float(z["s"])
    from sentence_transformers import SentenceTransformer
    m = MODELS[name]
    import torch
    model = SentenceTransformer(m["id"], device="cpu", trust_remote_code=False, model_kwargs={"dtype": torch.float32})
    if m.get("segment") or "sbert" in m["id"]:
        model.max_seq_length = 256  # PhoBERT has 258 positions; longer chunks are cut, as the model cards say
    docs = [m.get("d", "") + c["content"] for c in chunks]
    queries = [m.get("q", "") + q["cau_hoi"] for q in qs]
    if m.get("segment"):
        docs, queries = segment(docs), segment(queries)
    t = time.perf_counter()
    d = model.encode(docs, batch_size=8, normalize_embeddings=True, show_progress_bar=False)
    s = time.perf_counter() - t
    kw = {"prompt_name": m["query_prompt_name"]} if "query_prompt_name" in m else {}
    q = model.encode(queries, batch_size=16, normalize_embeddings=True, show_progress_bar=False, **kw)
    np.savez(cache, d=d, q=q, s=s)
    return d, q, s

def rank_of(order, gold):
    return order.index(gold) + 1 if gold in order else None

def metrics(ranks):
    n = len(ranks)
    r = lambda k: sum(1 for x in ranks if x and x <= k) / n
    mrr = sum(1 / x for x in ranks if x and x <= 10) / n
    ndcg = sum(1 / math.log2(x + 1) for x in ranks if x and x <= 10) / n
    return {"R@1": r(1), "R@3": r(3), "R@8": r(8), "MRR@10": mrr, "nDCG@10": ndcg}

out = {}
for name in sys.argv[1:] or MODELS:
    d, q, secs = embed(name)
    res = {"dense": [], "hybrid": []}
    per = {}
    for qi, item in enumerate(qs):
        ids = members[item["course"]]
        sims = d[ids] @ q[qi]
        dense = [ids[j] for j in np.argsort(-sims)][:30]
        scores = bm25[item["course"]].get_scores(tok(item["cau_hoi"]))
        sparse = [ids[j] for j in np.argsort(-scores)][:30]
        fused = {}
        for ranking in (dense, sparse):
            for r, c in enumerate(ranking):
                fused[c] = fused.get(c, 0) + 1 / (60 + r + 1)
        hybrid = sorted(fused, key=lambda c: -fused[c])[:30]
        for cfg, order in (("dense", dense), ("hybrid", hybrid)):
            rk = rank_of(order, item["gold"])
            res[cfg].append(rk)
            per.setdefault(item["course"], {}).setdefault(cfg, []).append(rk)
    out[name] = {"chunk_seconds": round(secs, 1), **{cfg: metrics(v) for cfg, v in res.items()},
                 "per_course_mrr": {k: {cfg: round(metrics(v)["MRR@10"], 3) for cfg, v in p.items()} for k, p in per.items()},
                 "ranks": res}
    m = out[name]
    print(f"{name:20s} dense MRR {m['dense']['MRR@10']:.3f} R@1 {m['dense']['R@1']:.3f} R@8 {m['dense']['R@8']:.3f} | "
          f"hybrid MRR {m['hybrid']['MRR@10']:.3f} R@1 {m['hybrid']['R@1']:.3f} R@8 {m['hybrid']['R@8']:.3f} | {secs:.0f}s", flush=True)
    prev = json.load(open(HERE / "results.json")) if (HERE / "results.json").exists() else {}
    prev[name] = m
    json.dump(prev, open(HERE / "results.json", "w"), indent=1)
print(f"questions={len(qs)} chunks={len(chunks)}")
