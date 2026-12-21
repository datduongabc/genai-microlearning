"""Paired percentile bootstrap for module warning rates and item-level agreement."""
import json
import random
from collections import defaultdict
from statistics import fmean

from scripts.module_audit import CLAUDE, JUDGE, OUT, collect

SEED = 20261221
N = 20000
MODELS = (CLAUDE, JUDGE)


def agreement(labels):
    # Rows are Claude, columns Gemini. Index 1 means a warning.
    table = [[0, 0], [0, 0]]
    for a, b in labels:
        table[int(a)][int(b)] += 1
    return metrics(table)


def metrics(table):
    (tn, fp), (fn, tp) = table
    n = tn + fp + fn + tp
    chance = (tn + fp) * (tn + fn) + (fn + tp) * (fp + tp)
    return {"matrix": table, "agreement": (tn + tp) / n,
            "kappa": ((tn + tp) * n - chance) / (n*n - chance) if chance < n*n else None}


def interval(values):
    values.sort()
    return [values[int(len(values) * p)] for p in (0.025, 0.975)]


def paired(rows, model, draws):
    pairs = defaultdict(lambda: defaultdict(list))
    for (pair, group, _), labels in rows.items():
        pairs[pair][group].append(labels[model])
    rates = [(fmean(groups["rag_llm"]), fmean(groups["llm_no_rag"])) for _, groups in sorted(pairs.items())]
    differences = [a-b for a, b in rates]
    return {"rag": fmean(a for a, _ in rates), "no_rag": fmean(b for _, b in rates),
            "difference": fmean(differences),
            "ci95": interval([fmean(differences[i] for i in draw) for draw in draws])}


def kappa_bootstrap(rows, pairs, draws):
    # Combine whole topic tables, preserving both arms and all items from a sampled topic.
    tables = [agreement((v[CLAUDE], v[JUDGE]) for key, v in rows.items() if key[0] == pair)["matrix"]
              for pair in pairs]
    values = []
    for draw in draws:
        table = [[sum(tables[i][a][b] for i in draw) for b in range(2)] for a in range(2)]
        kappa = metrics(table)["kappa"]
        if kappa is not None:
            values.append(kappa)
    return {"kappa_ci95": interval(values) if values else None, "valid_draws": len(values)}


def report():
    claude, gemini = (collect(model=m) for m in MODELS)
    if claude.keys() != gemini.keys():
        raise ValueError("Unmatched judges")
    rows = {}
    for path, name in claude:
        if name.endswith(".control"):
            continue
        pair, group = path.removesuffix(".json").rsplit("-", 1)
        rows[pair, group, name] = {CLAUDE: not claude[path, name]["ok"], JUDGE: not gemini[path, name]["ok"]}
    pairs = sorted({key[0] for key in rows})
    if len(rows) != 505 or len(pairs) != 10:
        raise ValueError("Expected 505 items from ten pairs")
    rng = random.Random(SEED)
    draws = [rng.choices(range(len(pairs)), k=len(pairs)) for _ in range(N)]
    result = {"judges": MODELS, "seed": SEED, "replicates": N, "parts": {}}
    for part in ("all", "content", "example", "quiz", "practice"):
        subset = {k: v for k, v in rows.items() if part == "all" or k[2].startswith(part + ".")}
        if {k[0] for k in subset} != set(pairs):
            raise ValueError("Incomplete pairs")
        result["parts"][part] = {
            **agreement((v[MODELS[0]], v[MODELS[1]]) for v in subset.values()),
            **kappa_bootstrap(subset, pairs, draws),
            "paired": {model: paired(subset, model, draws) for model in MODELS},
        }
    return result


if __name__ == "__main__":
    output = report()
    (OUT / "statistics.json").write_text(json.dumps(output, indent=2) + "\n")
    print(output["parts"]["all"])
