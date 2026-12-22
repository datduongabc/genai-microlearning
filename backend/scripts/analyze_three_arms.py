"""Compare lecturer-written modules, modules made with the system, and AI without sources.

    PYTHONPATH=. uv run python scripts/analyze_three_arms.py --margin 0.5 --planned-topics 12 \\
        --human rater-1.csv --human rater-2.csv --time bai-soan-*.json --time thoi-gian-duyet-*.json \\
        --guess rater-1=doan-nhom-1.csv --out report.json

The rater files are those of the study page, the time files those of the authoring forms
(app/study/authoring.py). Agree on the margin and the planned number of topics before any rating.

- Quality: a module's score is the mean of the nine criteria, then of its raters. The system passes when
  the lower end of the two-sided 90% interval of (system - lecturer) over topics is above -margin, which is
  a one-sided 5% test. Only topics with all three modules rated in full by the same raters (at least two)
  count, and with fewer than planned the result is marked as a pilot.
- Time: the ratio system/lecturer per topic, on a log scale, with its 95% interval.
- Agreement: one-way ICC, which fits subjects rated by different people and, like every one-way ICC,
  counts a rater being stricter as disagreement; Fleiss' kappa for "has an unsupported statement".

Agreement with the AI judges is in analyze_study.py, which reads the same files.
"""
import argparse
import csv
import json
import math
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import mean, stdev

from scipy import stats

from scripts.analyze_study import CRITERIA, _human_rows, fleiss_kappa, holm

ARMS = {"human": "Giảng viên tự soạn", "rag_llm": "Dùng hệ thống", "llm_no_rag": "AI không có tài liệu"}
MIN_RATERS = 2


def interval(values: list[float], confidence: float) -> tuple[float, float] | None:
    if len(values) < 2:
        return None
    half = stats.t.ppf((1 + confidence) / 2, len(values) - 1) * stdev(values) / math.sqrt(len(values))
    # Plain numbers: scipy's own type turns the verdict into one that JSON cannot hold.
    return float(mean(values) - half), float(mean(values) + half)


def icc_oneway(units: list[list[float]]) -> dict | None:
    """ICC(1,1) and ICC(1,k) of Shrout and Fleiss (1979), for units with the same number of raters."""
    n, k = len(units), len(units[0]) if units else 0
    if n < 2 or k < 2 or any(len(u) != k for u in units):
        return None
    grand = mean(x for u in units for x in u)
    between = k * sum((mean(u) - grand) ** 2 for u in units) / (n - 1)
    within = sum((x - mean(u)) ** 2 for u in units for x in u) / (n * (k - 1))
    if between == 0 and within == 0:
        return None
    return {"units": n, "raters": k, "single": (between - within) / (between + (k - 1) * within),
            "average": (between - within) / between if between else None}


def load_ratings(paths: list[Path]) -> dict[str, dict[str, dict[str, object]]]:
    """topic -> rater -> arm -> that rater's row."""
    ratings: dict = defaultdict(lambda: defaultdict(dict))
    names = [path.stem for path in paths]
    if len(set(names)) != len(names):
        raise SystemExit("Hai tệp người chấm cùng tên; hãy đổi tên một tệp.")
    for path in paths:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            flaws = {row["anon_id"]: row.get("quiz_flaws") for row in csv.DictReader(handle)}
        for row in _human_rows(str(path)):
            if row.group not in ARMS:
                raise SystemExit(f"{path}: {row.anon_id} không có nhóm; hãy tải lại CSV từ trang nghiên cứu.")
            if row.group in ratings[row.pair_id][path.stem]:
                raise SystemExit(f"{path}: chủ đề {row.pair_id} có hai bài nhóm {row.group}.")
            ratings[row.pair_id][path.stem][row.group] = (row, int(flaws[row.anon_id]) if flaws[row.anon_id] else None)
    return ratings


def complete_topics(ratings) -> tuple[dict, list[str]]:
    """The topics whose three modules the same raters rated on every criterion, with just those raters:
    a rater who saw only one of the three would move that arm by how strict they are."""
    complete, left_out = {}, []
    for topic, raters in sorted(ratings.items()):
        full = {name: arms for name, arms in raters.items()
                if set(arms) == set(ARMS) and all(len(row.scores) == len(CRITERIA) for row, _ in arms.values())}
        if len(full) >= MIN_RATERS:
            complete[topic] = full
        else:
            left_out.append(topic)
    return complete, left_out


def quality(topics: dict, margin: float, planned: int) -> dict:
    def score(topic, arm, criterion=None):
        return mean(row.scores[c] for row, _ in (arms[arm] for arms in topics[topic].values())
                    for c in ([criterion] if criterion else CRITERIA))

    arms = {}
    for arm in ARMS:
        rows = [raters[name][arm] for raters in topics.values() for name in raters]
        counted = [flaws for _, flaws in rows if flaws is not None]
        noted = [row.hallucinated for row, _ in rows if row.hallucinated is not None]
        arms[arm] = {"mean": mean(score(t, arm) for t in topics) if topics else None,
                     "criteria": {c: mean(score(t, arm, c) for t in topics) if topics else None for c in CRITERIA},
                     "unsupported_rate": mean(noted) if noted else None,
                     "quiz_flaws_per_module": mean(counted) if counted else None}

    def compare(first, second):
        diffs = [score(t, first) - score(t, second) for t in topics]
        criteria = {}
        for c in CRITERIA:
            d = [score(t, first, c) - score(t, second, c) for t in topics]
            # Equal scores everywhere are no evidence of a difference; scipy cannot say so itself.
            criteria[c] = {"diff": mean(d) if d else None, "p": float(stats.wilcoxon(d).pvalue) if any(d) else 1.0}
        for c, adjusted in zip(CRITERIA, holm([criteria[c]["p"] for c in CRITERIA]), strict=True):
            criteria[c]["p_holm"] = adjusted
        return {"diff": mean(diffs) if diffs else None, "sd": stdev(diffs) if len(diffs) > 1 else None,
                "ci90": interval(diffs, 0.90), "criteria": criteria}

    primary = compare("rag_llm", "human")
    pilot = len(topics) < planned
    return {"topics": len(topics), "planned_topics": planned, "pilot": pilot, "margin": margin,
            "arms": arms, "system_minus_lecturer": primary,
            # A pilot gives an estimate, never the verdict the planned number of topics was chosen for.
            "not_worse": primary["ci90"][0] > -margin if primary["ci90"] and not pilot else None,
            "system_minus_no_sources": compare("rag_llm", "llm_no_rag")}


def rater_agreement(topics: dict) -> dict:
    # The interval of an ICC needs a fixed number of raters, so the most common number is kept.
    sizes = [len(raters) for raters in topics.values()]
    k = max(set(sizes), key=lambda s: (sizes.count(s), s)) if sizes else 0
    units = [[raters[name][arm][0] for name in sorted(raters)] for raters in topics.values() if len(raters) == k for arm in ARMS]
    noted = [[row.hallucinated for row in unit] for unit in units if all(row.hallucinated is not None for row in unit)]
    return {"icc": icc_oneway([[mean(row.scores[c] for c in CRITERIA) for row in unit] for unit in units]),
            "unsupported_kappa": fleiss_kappa([[sum(u), len(u) - sum(u)] for u in noted]) if noted else None}


def load_times(paths: list[Path]) -> dict[str, dict[str, dict]]:
    """topic -> "human" or "rag_llm" -> hands-on and elapsed seconds."""
    times: dict = defaultdict(dict)
    for path in paths:
        data = json.loads(path.read_text(encoding="utf-8"))
        timing = data.get("timing")
        if not timing or not timing.get("finished_at"):
            raise SystemExit(f"{path}: không phải tệp kết quả đã hoàn tất (có thể là bản nháp).")
        arm = {"author": "human", "review": "rag_llm"}[data["mode"]]
        if arm in times[data["pair_id"]]:
            raise SystemExit(f"{path}: chủ đề {data['topic']!r} có hai tệp thời gian cùng nhóm.")
        started, finished = (datetime.fromisoformat(timing[k]) for k in ("started_at", "finished_at"))
        wait = timing.get("generation_seconds") or 0
        if arm == "rag_llm" and not wait:
            print(f"Cảnh báo: {path.name} không có thời gian chờ AI, nên thời gian tổng bị tính thiếu.")
        if timing["active_seconds"] <= 0:
            raise SystemExit(f"{path}: thời gian thao tác bằng 0.")
        times[data["pair_id"]][arm] = {"hands_on": timing["active_seconds"],
                                       "elapsed": (finished - started).total_seconds() + wait}
    return times


def time_report(times: dict) -> dict:
    both = {topic: arms for topic, arms in times.items() if len(arms) == 2}
    report = {"topics": len(both), "left_out": sorted(set(times) - set(both))}
    for kind in ("hands_on", "elapsed"):
        logs = [math.log(arms["rag_llm"][kind] / arms["human"][kind]) for arms in both.values()]
        ci = interval(logs, 0.95)
        report[kind] = {
            "lecturer_minutes": mean(a["human"][kind] for a in both.values()) / 60 if both else None,
            "system_minutes": mean(a["rag_llm"][kind] for a in both.values()) / 60 if both else None,
            "ratio": math.exp(mean(logs)) if logs else None, "ci95": [math.exp(x) for x in ci] if ci else None}
    return report


def guess_report(guesses: list[str], raters: list[Path]) -> dict:
    """How often raters told the arm. Near one third means the blinding held."""
    truth = {path.stem: {row.anon_id: row.group for row in _human_rows(str(path))} for path in raters}
    right = total = 0
    for item in guesses:
        name, _, path = item.partition("=")
        if name not in truth:
            raise SystemExit(f"--guess {item}: không có tệp người chấm tên {name!r}")
        with open(path, encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                if row["guess"]:
                    if row["guess"] not in ARMS or row["anon_id"] not in truth[name]:
                        raise SystemExit(f"{path}: dòng không hợp lệ {row}")
                    total += 1
                    right += row["guess"] == truth[name][row["anon_id"]]
    return {"guesses": total, "right": right, "rate": right / total if total else None}


def show(report: dict) -> None:
    def f(x, digits=2):
        return "-" if x is None else f"{x:.{digits}f}"

    q = report["quality"]
    print(f"Số chủ đề đủ ba bài: {q['topics']}/{q['planned_topics']}" + ("  (THỬ NGHIỆM BAN ĐẦU)" if q["pilot"] else ""))
    if report["left_out"]:
        print("Bị loại vì thiếu bài hoặc thiếu lượt chấm: " + ", ".join(report["left_out"]))
    for arm, name in ARMS.items():
        a = q["arms"][arm]
        print(f"  {name:<22} điểm {f(a['mean'])}  có thông tin không căn cứ {f(a['unsupported_rate'])}  "
              f"lỗi câu hỏi mỗi bài {f(a['quiz_flaws_per_module'])}")
    main = q["system_minus_lecturer"]
    if main["ci90"]:
        verdict = {True: "không kém quá mức cho phép", False: "chưa chứng minh được là không kém",
                   None: "chưa đủ chủ đề để kết luận"}[q["not_worse"]]
        print(f"Hệ thống trừ giảng viên: {f(main['diff'])}, khoảng tin cậy 90% [{f(main['ci90'][0])}; {f(main['ci90'][1])}], "
              f"mức cho phép -{q['margin']}: {verdict}")
    for title, key in (("Hệ thống trừ giảng viên", "system_minus_lecturer"), ("Hệ thống trừ AI không có tài liệu", "system_minus_no_sources")):
        print(f"\n{title}, theo tiêu chí (chênh, p Holm)")
        for c, r in q[key]["criteria"].items():
            print(f"  {c:<22}{f(r['diff']):>7}{f(r['p_holm'], 3):>8}")
    icc = report["agreement"]["icc"]
    print(f"\nĐồng thuận: ICC một người {f(icc and icc['single'])}, ICC trung bình {f(icc and icc['average'])}, "
          f"kappa thông tin không căn cứ {f(report['agreement']['unsupported_kappa'])}")
    if "time" in report:
        for kind, name in (("hands_on", "Thời gian thao tác"), ("elapsed", "Thời gian tổng")):
            t = report["time"][kind]
            ci = t["ci95"] and f"[{f(t['ci95'][0])}; {f(t['ci95'][1])}]"
            print(f"{name}: giảng viên {f(t['lecturer_minutes'], 0)} phút, hệ thống {f(t['system_minutes'], 0)} phút, "
                  f"tỷ lệ {f(t['ratio'])} {ci or ''} ({report['time']['topics']} chủ đề)")
    if "guesses" in report:
        print(f"Đoán đúng nhóm: {report['guesses']['right']}/{report['guesses']['guesses']} (đoán bừa khoảng 0.33)")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--human", type=Path, nargs="+", action="extend", required=True, help="rater CSVs of the study page")
    parser.add_argument("--time", type=Path, nargs="+", action="extend", help="result files of the authoring forms")
    parser.add_argument("--guess", nargs="+", action="extend", help="<rater file name>=<csv with anon_id,guess>")
    parser.add_argument("--margin", type=float, required=True, help="largest acceptable loss on the 1-5 scale")
    parser.add_argument("--planned-topics", type=int, required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    if args.margin <= 0:
        parser.error("--margin must be positive")
    topics, left_out = complete_topics(load_ratings(args.human))
    report = {"quality": quality(topics, args.margin, args.planned_topics), "left_out": left_out,
              "agreement": rater_agreement(topics)}
    if args.time:
        report["time"] = time_report(load_times(args.time))
    if args.guess:
        report["guesses"] = guess_report(args.guess, args.human)
    show(report)
    if args.out:
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
