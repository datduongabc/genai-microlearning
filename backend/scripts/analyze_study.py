"""Phân tích kết quả chấm của nghiên cứu RAG so với không RAG.

    PYTHONPATH=. uv run python scripts/analyze_study.py <judge.jsonl>... [--human <rater.csv>]... [--out <report.json>]

--claims <claims.jsonl>... thêm metric R9 từ run_claim_judge.py, cộng tử số/mẫu số
theo mô hình và nhóm, loại gói có bộ đối chiếu chưa đủ khỏi tỉ lệ claim không có căn cứ.

Đầu vào là các tệp do scripts/run_judge.py ghi, và tuỳ chọn các tệp CSV điểm, mỗi người chấm một
tệp (cột anon_id cùng các cột tiêu chí, xem docs/rubric.md). Các dòng được tách theo mô hình chấm ghi trong dòng, không
theo tệp: một tệp có thể chứa nhiều mô hình chấm, và một mô hình chấm có thể nằm ở nhiều tệp. Với từng
mô hình chấm:

- điểm trung bình mỗi tiêu chí của từng nhóm;
- Wilcoxon signed-rank hai phía trên các cặp cùng chủ đề (rag_llm trừ llm_no_rag) cho từng tiêu chí,
  kèm p đã hiệu chỉnh Holm cho chín tiêu chí. Các cặp chênh 0 bị loại theo cách của Wilcoxon;
- McNemar chính xác (kiểm nhị thức trên các cặp bất đồng) cho "có ít nhất một hallucination".

Giữa từng cặp mô hình chấm, và giữa mỗi mô hình chấm với người: Spearman, kappa trọng số bậc hai và AC2
của Gwet trọng số bậc hai trên thang 1-5, ghép theo mã ẩn danh. Một chỉ số không xác định (ví dụ mọi điểm bằng nhau) ghi là null.

Lặp --human cho mỗi người chấm (scripts/export_human_ratings.py xuất sẵn mỗi người một tệp). Các tệp
có pair_id và group ghép được với điểm chấm ngoài ứng dụng dù mã hiển thị khác nhau. Wilcoxon và
McNemar được tính riêng cho từng người, trên các cặp đủ dữ liệu. Từ hai
người trở lên còn có đồng thuận giữa từng cặp người và độ tin cậy của cả nhóm: Krippendorff's alpha
thứ bậc trên mọi điểm, Fleiss' kappa trên các gói ai cũng chấm, và alpha khi thêm mỗi mô hình chấm
vào nhóm người như một người chấm nữa.
"""

import argparse
import csv
import itertools
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path

from scipy import stats

from app.generation.claim_evaluation import ClaimEvaluation
from app.generation.evaluation import ModuleEvaluation
from app.study.results import CRITERIA

# CRITERIA là chín tiêu chí chấm điểm của rubric v3, theo đúng thứ tự của rubric. Danh sách
# hallucination_findings, được phân tích bằng McNemar chứ không bằng điểm.
SCALE = range(1, 6)
ItemKey = tuple[str, str]
MODULE_GROUPS = {"rag_llm", "llm_no_rag", "human"}


@dataclass(frozen=True)
class Judged:
    anon_id: str
    pair_id: str
    group: str
    scores: dict[str, int]
    hallucinated: bool | None

    @property
    def key(self) -> ItemKey:
        return self.pair_id, self.group


def load_judgements(paths: list[str]) -> dict[str, list[Judged]]:
    """Các dòng chấm của mọi tệp, tách theo mô hình chấm. Một gói được cùng mô hình chấm chấm hai lần thì
    dừng: giữ lần nào cũng là chọn điểm một cách tuỳ tiện."""
    by_judge: dict[str, dict[str, Judged]] = {}
    for path in paths:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            raw = json.loads(line)
            judged = by_judge.setdefault(raw["judge"], {})
            if raw["anon_id"] in judged:
                raise SystemExit(f"{path}: mô hình chấm {raw['judge']} chấm gói {raw['anon_id']} hai lần")
            evaluation = ModuleEvaluation.model_validate(raw["evaluation"])
            judged[raw["anon_id"]] = Judged(
                anon_id=raw["anon_id"], pair_id=raw["pair_id"], group=raw["group"],
                scores={c: getattr(evaluation, c).score for c in CRITERIA},
                hallucinated=bool(evaluation.hallucination_findings),
            )
    for judge, rows in by_judge.items():
        if len({r.key for r in rows.values()}) != len(rows):
            raise SystemExit(f"Mô hình chấm {judge} có nhiều dòng cho cùng một gói (pair_id, group).")
    return {judge: list(rows.values()) for judge, rows in by_judge.items()}


def _finite(value: float) -> float | None:
    return None if value is None or math.isnan(value) else float(value)


def group_means(rows: list[Judged]) -> dict[str, dict[str, float]]:
    means: dict[str, dict[str, float]] = {}
    for group in sorted({r.group for r in rows}):
        members = [r for r in rows if r.group == group]
        means[group] = {}
        for criterion in CRITERIA:
            scores = [r.scores[criterion] for r in members if criterion in r.scores]
            if scores:
                means[group][criterion] = sum(scores) / len(scores)
    return means


def pairs(rows: list[Judged]) -> list[tuple[Judged, Judged]]:
    """(rag_llm, llm_no_rag) cùng mã cặp. Gói thiếu bạn cặp không vào được phép kiểm ghép cặp."""
    by_group = {g: {r.pair_id: r for r in rows if r.group == g} for g in ("rag_llm", "llm_no_rag")}
    common = sorted(by_group["rag_llm"].keys() & by_group["llm_no_rag"].keys())
    return [(by_group["rag_llm"][p], by_group["llm_no_rag"][p]) for p in common]


def holm(p_values: list[float]) -> list[float]:
    order = sorted(range(len(p_values)), key=lambda i: p_values[i])
    adjusted = [0.0] * len(p_values)
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (len(p_values) - rank) * p_values[i]))
        adjusted[i] = running
    return adjusted


def compare_groups(rows: list[Judged]) -> dict[str, dict]:
    matched = pairs(rows)
    result = {}
    for c in CRITERIA:
        diffs = [rag.scores[c] - no_rag.scores[c] for rag, no_rag in matched if c in rag.scores and c in no_rag.scores]
        if not diffs:
            statistic, p = None, None
        elif any(diffs):
            test = stats.wilcoxon(diffs)
            statistic, p = float(test.statistic), float(test.pvalue)
        else:
            # Mọi cặp bằng nhau: không có bằng chứng nào về khác biệt; scipy không tính được.
            statistic, p = 0.0, 1.0
        result[c] = {
            "n": len(diffs), "mean_diff": sum(diffs) / len(diffs) if diffs else None,
            "statistic": statistic, "p": p, "p_holm": None,
        }
    tested = [c for c in CRITERIA if result[c]["p"] is not None]
    for c, adjusted in zip(tested, holm([result[c]["p"] for c in tested]), strict=True):
        result[c]["p_holm"] = adjusted
    return result


def mcnemar_hallucination(rows: list[Judged]) -> dict:
    matched = [(r, n) for r, n in pairs(rows) if r.hallucinated is not None and n.hallucinated is not None]
    rag_only = sum(1 for rag, no_rag in matched if rag.hallucinated and not no_rag.hallucinated)
    no_rag_only = sum(1 for rag, no_rag in matched if no_rag.hallucinated and not rag.hallucinated)
    discordant = rag_only + no_rag_only
    p = stats.binomtest(rag_only, discordant, 0.5).pvalue if discordant else 1.0
    return {
        "n": len(matched), "rag_only": rag_only, "no_rag_only": no_rag_only,
        "rag_rate": sum(r.hallucinated for r, _ in matched) / len(matched) if matched else None,
        "no_rag_rate": sum(n.hallucinated for _, n in matched) / len(matched) if matched else None,
        "p": float(p) if matched else None,
    }


def quadratic_weighted_kappa(first: list[int], second: list[int]) -> float | None:
    """Kappa trọng số bậc hai trên đủ năm mức của thang, kể cả mức không ai dùng tới."""
    k, n = len(SCALE), len(first)
    index = {level: i for i, level in enumerate(SCALE)}
    observed = [[0.0] * k for _ in range(k)]
    for a, b in zip(first, second, strict=True):
        observed[index[a]][index[b]] += 1
    rows = [sum(observed[i]) for i in range(k)]
    cols = [sum(observed[i][j] for i in range(k)) for j in range(k)]
    weight = [[(i - j) ** 2 / (k - 1) ** 2 for j in range(k)] for i in range(k)]
    seen = sum(weight[i][j] * observed[i][j] for i in range(k) for j in range(k)) / n
    expected = sum(weight[i][j] * rows[i] * cols[j] for i in range(k) for j in range(k)) / n**2
    return None if expected == 0 else 1 - seen / expected


def gwet_ac2(first: list[int], second: list[int]) -> float | None:
    """AC2 của Gwet với trọng số bậc hai trên đủ năm mức, cho hai người chấm (Gwet 2014, chương 3).
    Báo cạnh kappa vì khi điểm dồn về một đầu thang, kappa có thể thấp dù hai bên gần như đồng ý,
    còn AC2 ít đổi theo phân bố điểm hơn (Quarfoot & Levine 2016)."""
    k, n = len(SCALE), len(first)
    weight = [[1 - (i - j) ** 2 / (k - 1) ** 2 for j in range(k)] for i in range(k)]
    index = {level: i for i, level in enumerate(SCALE)}
    seen = sum(weight[index[a]][index[b]] for a, b in zip(first, second, strict=True)) / n
    share = [(first.count(level) + second.count(level)) / (2 * n) for level in SCALE]
    chance = sum(map(sum, weight)) / (k * (k - 1)) * sum(p * (1 - p) for p in share)
    return None if chance == 1 else (seen - chance) / (1 - chance)


def _squared_difference(metric: str, levels: list[int], totals: dict[int, int]):
    """delta^2 giữa hai giá trị theo loại thang của Krippendorff (2011)."""
    if metric == "nominal":
        return lambda c, k: 0.0 if c == k else 1.0
    if metric == "interval":
        return lambda c, k: float(c - k) ** 2
    if metric == "ordinal":
        position = {level: i for i, level in enumerate(levels)}

        def ordinal(c, k):
            low, high = sorted((position[c], position[k]))
            between = sum(totals.get(levels[g], 0) for g in range(low, high + 1))
            return (between - (totals.get(c, 0) + totals.get(k, 0)) / 2) ** 2

        return ordinal
    raise ValueError(f"unknown metric {metric!r}")


def krippendorff_alpha(units: list[list[int]], metric: str = "ordinal", levels=SCALE) -> float | None:
    """Alpha của Krippendorff qua ma trận trùng khớp: mỗi đơn vị là danh sách điểm mà các người chấm
    đã cho nó (thiếu người nào thì bỏ người đó). Đơn vị chỉ có một điểm không ghép cặp được nên bị bỏ,
    vì thế alpha dùng được mọi điểm có sẵn chứ không chỉ những đơn vị ai cũng chấm. None khi không có
    biến thiên nào (mọi điểm bằng nhau), lúc đó không có bất đồng kỳ vọng để so."""
    levels = list(levels)
    pairable = [u for u in units if len(u) >= 2]
    coincidence: dict[tuple[int, int], float] = {}
    for values in pairable:
        m = len(values)
        for i, c in enumerate(values):
            for j, k in enumerate(values):
                if i != j:
                    coincidence[(c, k)] = coincidence.get((c, k), 0.0) + 1 / (m - 1)
    totals: dict[int, float] = {}
    for (c, _), weight in coincidence.items():
        totals[c] = totals.get(c, 0.0) + weight
    n = sum(totals.values())
    if n <= 1:
        return None
    delta = _squared_difference(metric, levels, totals)
    observed = sum(w * delta(c, k) for (c, k), w in coincidence.items())
    expected = sum(totals[c] * totals[k] * delta(c, k) for c in totals for k in totals)
    if expected == 0:
        return None
    return 1 - (n - 1) * observed / expected


def fleiss_kappa(counts: list[list[int]]) -> float | None:
    """Kappa của Fleiss (1971), thang danh nghĩa. Mỗi dòng là một đối tượng, mỗi cột một hạng mục,
    ô là số người xếp đối tượng đó vào hạng mục đó; mọi dòng phải cùng số người chấm."""
    if not counts:
        return None
    raters = sum(counts[0])
    if raters < 2 or any(sum(row) != raters for row in counts):
        raise ValueError("Fleiss' kappa needs the same number (at least two) of raters for every item")
    subjects = len(counts)
    agreement_per_item = [(sum(x * x for x in row) - raters) / (raters * (raters - 1)) for row in counts]
    observed = sum(agreement_per_item) / subjects
    shares = [sum(row[j] for row in counts) / (subjects * raters) for j in range(len(counts[0]))]
    expected = sum(p * p for p in shares)
    return None if expected == 1 else (observed - expected) / (1 - expected)


def reliability(raters: dict[str, dict[str | ItemKey, dict[str, int]]]) -> dict[str, dict]:
    """Độ tin cậy của cả nhóm người chấm cho từng tiêu chí: alpha thứ bậc của Krippendorff trên mọi
    điểm đã cho (chịu được ô thiếu), và kappa của Fleiss trên các gói mà ai cũng chấm, như góp ý yêu
    cầu. Fleiss coi thang 1-5 là danh nghĩa nên thường thấp hơn alpha thứ bậc trên cùng dữ liệu."""
    result = {}
    for c in CRITERIA:
        codes = sorted({code for scores in raters.values() for code, s in scores.items() if c in s})
        units = [[scores[code][c] for scores in raters.values() if c in scores.get(code, {})] for code in codes]
        pairable = [u for u in units if len(u) >= 2]
        if not pairable:
            continue
        complete = [u for u in units if len(u) == len(raters)]
        counts = [[u.count(level) for level in SCALE] for u in complete]
        result[c] = {
            "raters": len(raters), "units": len(pairable), "complete_units": len(complete),
            "krippendorff_alpha_ordinal": krippendorff_alpha(pairable, "ordinal"),
            "krippendorff_alpha_interval": krippendorff_alpha(pairable, "interval"),
            "fleiss_kappa": fleiss_kappa(counts) if complete else None,
        }
    return result


def scores_by_code(rows: list[Judged]) -> dict[str, dict[str, int]]:
    return {r.anon_id: r.scores for r in rows}


def scores_by_item(rows: list[Judged]) -> dict[ItemKey, dict[str, int]]:
    return {r.key: r.scores for r in rows}


def agreement(first: dict[str | ItemKey, dict[str, int]], second: dict[str | ItemKey, dict[str, int]]) -> dict[str, dict]:
    """Chỉ số đồng thuận cho từng tiêu chí mà cả hai bên cùng chấm, ghép theo mã ẩn danh."""
    result = {}
    for c in CRITERIA:
        codes = sorted(code for code in first.keys() & second.keys() if c in first[code] and c in second[code])
        if not codes:
            continue
        a = [first[code][c] for code in codes]
        b = [second[code][c] for code in codes]
        spearman = stats.spearmanr(a, b).statistic if len(codes) > 1 and len(set(a)) > 1 and len(set(b)) > 1 else None
        result[c] = {"n": len(codes), "spearman": _finite(spearman), "kappa": quadratic_weighted_kappa(a, b),
                     "ac2": gwet_ac2(a, b)}
    return result


def _human_rows(path: str) -> list[Judged]:
    """A blank score is missing. A blank notes cell records no finding, unless the column is absent."""
    ratings: dict[str, Judged] = {}
    with open(path, encoding="utf-8-sig", newline="") as handle:
        for line, row in enumerate(csv.DictReader(handle), start=2):
            code = (row.get("anon_id") or "").strip()
            if not code:
                raise SystemExit(f"{path}:{line}: thiếu anon_id")
            if code in ratings:
                raise SystemExit(f"{path}:{line}: anon_id {code} xuất hiện hai lần; mỗi tệp chỉ một người chấm")
            pair = (row.get("pair_id") or "").strip()
            group = (row.get("group") or "").strip()
            if (pair or group) and (not pair or group not in MODULE_GROUPS):
                raise SystemExit(f"{path}:{line}: cần cả pair_id và group hợp lệ")
            scores = {}
            for c in CRITERIA:
                value = (row.get(c) or "").strip()
                if not value:
                    continue
                if not value.isdigit() or int(value) not in SCALE:
                    raise SystemExit(f"{path}:{line}: {c} = {value!r}, phải là số nguyên từ 1 đến 5")
                scores[c] = int(value)
            notes = row.get("hallucination_notes")
            ratings[code] = Judged(code, pair, group, scores, bool(notes.strip()) if notes is not None else None)
    return list(ratings.values())


def load_human(path: str) -> dict[str, dict[str, int]]:
    """Read scores by display code, for callers that do not need pair metadata."""
    return scores_by_code(_human_rows(path))


def _load_humans(paths: list[str], judges: dict[str, list[Judged]]) -> dict[str, list[Judged]]:
    """Mỗi tệp một người chấm, đặt tên theo tên tệp không đuôi."""
    humans: dict[str, list[Judged]] = {}
    judged_codes: dict[str, set[ItemKey]] = {}
    for rows in judges.values():
        for row in rows:
            judged_codes.setdefault(row.anon_id, set()).add(row.key)
    judged_keys = {key for keys in judged_codes.values() for key in keys}
    for path in paths:
        name = Path(path).stem
        if name in humans:
            raise SystemExit(f"{path}: hai tệp người chấm cùng tên {name!r}; đổi tên một tệp")
        aligned = []
        for row in _human_rows(path):
            if row.pair_id:
                aligned.append(row)
                continue
            candidates = judged_codes.get(row.anon_id, set())
            if len(candidates) > 1:
                raise SystemExit(f"{path}: mã {row.anon_id} không duy nhất; xuất lại CSV có pair_id và group.")
            # A legacy CSV can use an exact display code from the matching judge export. Keep
            # unmatched legacy rows for agreement among humans without treating them as paired.
            pair, group = next(iter(candidates), (row.anon_id, ""))
            aligned.append(Judged(row.anon_id, pair, group, row.scores, row.hallucinated))
        keys = {r.key for r in aligned}
        if len(keys) != len(aligned):
            raise SystemExit(f"{path}: có nhiều dòng cho cùng một gói (pair_id, group).")
        if judged_keys and not keys & judged_keys:
            raise SystemExit(f"{path}: không ghép được gói nào với mô hình chấm. Xuất CSV có pair_id và group "
                             "hoặc dùng judge.jsonl cùng nghiên cứu có chung mã hiển thị.")
        if not judged_keys and any(not r.group for r in aligned):
            raise SystemExit(f"{path}: nếu không có tệp Judge, CSV cần có pair_id và group.")
        humans[name] = aligned
    return humans


def _print_report(report: dict) -> None:
    def fmt(value) -> str:
        return "-" if value is None else f"{value:.3f}"

    results = ((role, name, result)
               for role, rows in (("Mô hình chấm", report["judges"]), ("Người chấm", report.get("humans", {})))
               for name, result in rows.items())
    for role, name, result in results:
        means = result["means"]
        print(f"\n== {role}: {name}")
        print(f"{'tiêu chí':<22}{'rag_llm':>9}{'no_rag':>9}{'chênh':>8}{'n':>4}{'p':>8}{'p Holm':>8}")
        for c in CRITERIA:
            w = result["wilcoxon"][c]
            print(
                f"{c:<22}{fmt(means.get('rag_llm', {}).get(c)):>9}{fmt(means.get('llm_no_rag', {}).get(c)):>9}"
                f"{fmt(w['mean_diff']):>8}{w['n']:>4}{fmt(w['p']):>8}{fmt(w['p_holm']):>8}"
            )
        m = result["mcnemar"]
        print(
            f"Có hallucination: rag_llm {fmt(m['rag_rate'])}, llm_no_rag {fmt(m['no_rag_rate'])}; "
            f"chỉ RAG {m['rag_only']}, chỉ không RAG {m['no_rag_only']}, McNemar p = {fmt(m['p'])} (n = {m['n']})"
        )
    for name, per_criterion in report["agreement"].items():
        print(f"\n== Đồng thuận {name}")
        print(f"{'tiêu chí':<22}{'n':>4}{'Spearman':>10}{'kappa':>8}{'AC2':>8}")
        for c, a in per_criterion.items():
            print(f"{c:<22}{a['n']:>4}{fmt(a['spearman']):>10}{fmt(a['kappa']):>8}{fmt(a['ac2']):>8}")
    for group, per_criterion in report.get("reliability", {}).items():
        print(f"\n== Độ tin cậy nhóm {group}")
        print(f"{'tiêu chí':<22}{'người':>6}{'gói':>5}{'đủ':>5}{'α thứ bậc':>11}{'α khoảng':>10}{'Fleiss κ':>10}")
        for c, r in per_criterion.items():
            print(f"{c:<22}{r['raters']:>6}{r['units']:>5}{r['complete_units']:>5}"
                  f"{fmt(r['krippendorff_alpha_ordinal']):>11}{fmt(r['krippendorff_alpha_interval']):>10}"
                  f"{fmt(r['fleiss_kappa']):>10}")
    if "claims" in report:
        print("\nR9 Content claims (pooled counts; incomplete references excluded):")
        print(json.dumps(report["claims"], ensure_ascii=False, indent=2))


def analyze_claims(paths: list[str]) -> dict:
    grouped = {}
    seen = set()
    judge_models = {}
    for path in paths:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            raw = json.loads(line)
            judge, model = raw["judge"], raw["judge_model"]
            if judge in judge_models and judge_models[judge] != model:
                raise SystemExit(f"{path}: conflicting R9 judge_model for {judge}: {judge_models[judge]} != {model}")
            judge_models[judge] = model
            key = (raw["judge"], raw["anon_id"])
            if key in seen:
                raise SystemExit(f"{path}: duplicate R9 assessment {key}")
            seen.add(key)
            evaluation = ClaimEvaluation.model_validate(raw["claim_evaluation"])
            grouped.setdefault(raw["judge"], {}).setdefault(raw["group"], []).append(evaluation)
    result = {}
    for judge, groups in grouped.items():
        result[judge] = {}
        for group, rows in groups.items():
            eligible = [r for r in rows if r.unsupported_rate is not None]
            claims = sum(r.total_claims for r in eligible)
            unsupported = sum(r.unsupported_claims for r in eligible)
            citations = sum(r.citation_count or 0 for r in rows)
            correct = sum(r.correct_citations or 0 for r in rows)
            result[judge][group] = {
                "packets": len(rows), "eligible_packets": len(eligible),
                "excluded_packets": len(rows) - len(eligible),
                "total_claims": claims, "unsupported_claims": unsupported,
                "unsupported_rate": unsupported / claims if claims else None,
                "citation_packets": sum(r.citations is not None for r in rows),
                "citation_count": citations, "correct_citations": correct,
                "citation_accuracy": correct / citations if citations else None,
            }
    return result


def _pair_report(rows: list[Judged]) -> dict:
    return {"means": group_means(rows), "wilcoxon": compare_groups(rows), "mcnemar": mcnemar_hallucination(rows)}


def main(argv: list[str] | None = None) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("judges", nargs="*", help="các tệp .jsonl của scripts/run_judge.py")
    parser.add_argument("--human", action="append", help="CSV điểm của một người chấm; lặp lại cho mỗi người")
    parser.add_argument("--claims", nargs="+", help="R9 JSONL from run_claim_judge.py")
    parser.add_argument("--out", type=Path, help="ghi thêm báo cáo dạng JSON vào tệp này")
    args = parser.parse_args(argv)
    if not (args.judges or args.human or args.claims):
        parser.error("cần ít nhất một tệp điểm Judge, --human hoặc --claims")

    loaded = load_judgements(args.judges)
    human_rows = _load_humans(args.human or [], loaded)
    report = {"judges": {name: _pair_report(rows) for name, rows in loaded.items()}, "agreement": {}}
    if human_rows:
        report["humans"] = {name: _pair_report(rows) for name, rows in human_rows.items()}
    if args.claims:
        report["claims"] = analyze_claims(args.claims)
    names = sorted(loaded)
    judges = {name: scores_by_item(rows) for name, rows in loaded.items()}
    humans = {name: scores_by_item(rows) for name, rows in human_rows.items()}
    for first, second in itertools.combinations(names, 2):
        report["agreement"][f"{first}~{second}"] = agreement(judges[first], judges[second])
    for name in names:
        for rater, human in humans.items():
            report["agreement"][f"{name}~{rater}"] = agreement(judges[name], human)
    for first, second in itertools.combinations(sorted(humans), 2):
        report["agreement"][f"{first}~{second}"] = agreement(humans[first], humans[second])
    if len(humans) >= 2:
        report["reliability"] = {"humans": reliability(humans)}
        for name in names:
            report["reliability"][f"humans+{name}"] = reliability({**humans, f"judge:{name}": judges[name]})

    _print_report(report)
    if args.out:
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
