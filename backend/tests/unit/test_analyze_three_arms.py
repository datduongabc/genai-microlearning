"""Expected values are worked out by hand from the definitions, not read from the code:

- Differences 0, 0.5, 1: mean 0.5, sd 0.5, t(0.95; 2) = 2.92, so the 90% interval is 0.5 +- 0.8430.
- One-way ICC of (1,2), (3,4), (5,6): between = 8, within = 0.5, so single = 7.5/8.5 and average = 7.5/8.
"""
import csv
import json

import pytest

from scripts import analyze_three_arms as arms

CRITERIA = arms.CRITERIA


def rater(path, topics, skip=(), flaws=1):
    """topics: name -> (lecturer, system, no sources), the same score on every criterion."""
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["anon_id", *CRITERIA, "hallucination_notes", "pair_id", "group", "quiz_flaws"])
        for t, scores in topics.items():
            for group, score in zip(arms.ARMS, scores, strict=True):
                if (t, group) not in skip:
                    writer.writerow([f"{t}-{group}", *[score] * len(CRITERIA),
                                     "made up" if group == "llm_no_rag" else "", t, group, flaws])
    return path


def timing(path, topic, mode, active, elapsed_minutes, wait=None):
    path.write_text(json.dumps({"mode": mode, "pair_id": topic, "topic": topic, "timing": {
        "active_seconds": active, "started_at": "2026-12-22T01:00:00.000Z",
        "finished_at": f"2026-12-22T{1 + elapsed_minutes // 60:02d}:{elapsed_minutes % 60:02d}:00.000Z",
        "generation_seconds": wait}}), encoding="utf-8")
    return path


def test_interval_and_icc_match_hand_computation():
    assert arms.interval([0, 0.5, 1], 0.90) == pytest.approx((-0.3430, 1.3430), abs=1e-3)
    assert arms.interval([1], 0.90) is None
    icc = arms.icc_oneway([[1, 2], [3, 4], [5, 6]])
    assert icc["single"] == pytest.approx(7.5 / 8.5) and icc["average"] == pytest.approx(7.5 / 8)
    # A rater who is always one point stricter lowers it: this is absolute agreement.
    assert arms.icc_oneway([[1, 1], [3, 3], [5, 5]])["single"] == 1


def test_direction_margin_and_pilot(tmp_path):
    topics = {"a": (4, 4, 2), "b": (4, 4, 2), "c": (3, 3, 2), "d": (5, 4, 2)}
    paths = [rater(tmp_path / f"r{i}.csv", topics) for i in (1, 2)]
    complete, left_out = arms.complete_topics(arms.load_ratings(paths))
    assert left_out == []
    report = arms.quality(complete, 1, 4)
    main = report["system_minus_lecturer"]
    assert main["diff"] == pytest.approx(-0.25)  # the system scored lower: negative
    assert main["ci90"][0] == pytest.approx(-0.25 - 2.3534 * 0.25, abs=1e-3)
    assert report["not_worse"] is True and report["pilot"] is False
    assert arms.quality(complete, 0.5, 4)["not_worse"] is False
    pilot = arms.quality(complete, 1, 12)
    assert pilot["pilot"] is True and pilot["not_worse"] is None  # an estimate only, whatever the interval
    assert report["arms"]["llm_no_rag"]["unsupported_rate"] == 1 and report["arms"]["human"]["unsupported_rate"] == 0
    assert report["arms"]["human"]["quiz_flaws_per_module"] == 1
    assert arms.rater_agreement(complete)["unsupported_kappa"] == 1


def test_a_topic_counts_only_with_two_raters_who_saw_all_three(tmp_path):
    topics = {"a": (4, 4, 2), "b": (4, 4, 2)}
    # A third rater who saw one module of "a" must not move that arm.
    paths = [rater(tmp_path / "r1.csv", topics), rater(tmp_path / "r2.csv", topics, skip={("b", "human")}),
             rater(tmp_path / "r3.csv", {"a": (1, 1, 1)}, skip={("a", "rag_llm"), ("a", "llm_no_rag")})]
    complete, left_out = arms.complete_topics(arms.load_ratings(paths))
    assert list(complete) == ["a"] and left_out == ["b"] and set(complete["a"]) == {"r1", "r2"}
    report = arms.quality(complete, 0.5, 1)
    assert report["arms"]["human"]["mean"] == 4 and report["not_worse"] is None


def test_time_ratio_counts_the_wait_only_in_elapsed(tmp_path):
    paths = []
    for t in ("a", "b"):
        paths += [timing(tmp_path / f"{t}1.json", t, "author", 6000, 120),
                  timing(tmp_path / f"{t}2.json", t, "review", 3000, 50, wait=600)]
    paths.append(timing(tmp_path / "c.json", "c", "author", 60, 1))
    report = arms.time_report(arms.load_times(paths))
    assert report["topics"] == 2 and report["left_out"] == ["c"]
    assert report["hands_on"]["ratio"] == pytest.approx(0.5) and report["elapsed"]["ratio"] == pytest.approx(0.5)
    draft = tmp_path / "draft.json"
    draft.write_text(json.dumps({"mode": "author", "pair_id": "a", "started_at": "x"}))
    with pytest.raises(SystemExit, match="bản nháp"):
        arms.load_times([draft])
    with pytest.raises(SystemExit, match="hai tệp"):
        arms.load_times([paths[0], paths[0]])


def test_whole_report_with_guesses(tmp_path, capsys):
    topics = {"a": (4, 4, 2), "b": (4, 5, 2), "c": (3, 3, 2)}
    paths = [str(rater(tmp_path / f"rater-{i}.csv", topics)) for i in (1, 2)]
    guess = tmp_path / "g.csv"
    guess.write_text("anon_id,guess\na-human,human\na-rag_llm,human\nb-human,\n", encoding="utf-8")
    out = tmp_path / "out.json"
    arms.main(["--human", *paths, "--margin", "0.5", "--planned-topics", "12", "--guess", f"rater-1={guess}", "--out", str(out)])
    report = json.loads(out.read_text())
    assert report["guesses"] == {"guesses": 2, "right": 1, "rate": 0.5}
    assert "THỬ NGHIỆM BAN ĐẦU" in capsys.readouterr().out
