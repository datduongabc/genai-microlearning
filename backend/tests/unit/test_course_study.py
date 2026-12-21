import json

from scripts.course_report import report
from scripts.course_study import BASE, COURSES, check, location
from scripts.shell_validation import replay


def test_sources_and_questions_are_frozen():
    manifests = {
        "shell-novice": "15790e3caf04acde2eeb9e39e839bd95345382356f5b4ea4494a2e2e4aa4dd2a",
        "git-novice": "4fcf1731c72dd1da1770aa3ea702ea755984e78f83fe5c8fc081201b25d71974",
        "sql-novice-survey": "07fda4efc98c1f08c007f04c117700f229d5f643d3750b3a6c7bb763bfcff2e3",
        "python-novice-inflammation": "61a017d812bb342a0a0ac72523af9f9565c732083e7c4d987de0ab6ba45524ab",
        "r-novice-inflammation": "8483afb6bb690be0ac3cbed1af4b56cef3fe9ee1106d2096fdedad89a3452a38",
    }
    assert {name: check(name)[2] for name in COURSES} == manifests


def test_course_report_replay():
    result = report()
    assert json.loads(json.dumps(result)) == json.loads((BASE / "summary.json").read_text())
    for group, n in (("new", 160), ("all", 200)):
        row = result[group]
        assert row["n"] == {"all": n, "pair": n * 3 // 4, "single": n // 4}
        for arm in row["r9"].values():
            assert arm["n"] == arm["answered"] + arm["refused"] == row["n"]["pair"]
            assert arm["both"] <= min(arm["correct"], arm["supported"]) <= arm["answered"]
        for method in row["complete"][5]:
            counts = [row["complete"][k][method]["all"] for k in (1, 3, 5, 10)]
            assert counts == sorted(counts)


def test_held_out_course_r9_contexts():
    for name in COURSES:
        questions, _, _ = check(name)
        rankings = replay(location(name))["rankings"]
        saved = json.loads((location(name) / "r9.json").read_text())
        contexts = {(r["id"], r["arm"]): r["passages"] for r in saved["rows"]}
        assert len(contexts) == 60
        for q in questions:
            if q["category"] == "multi":
                key = q["id"]
                full, missing = contexts[key, "full"], contexts[key, "missing"]
                assert len(set(full)) == len(set(missing)) == 3
                assert sum(a != b for a, b in zip(full, missing, strict=True)) == 1
                assert set(q["required"]) <= set(full)
                assert len(set(q["required"]) & set(missing)) == 1
                assert set(missing) <= set(rankings["hybrid"][key]) | set(q["required"])


def test_exported_questions_match_source_labels():
    combined = json.loads((BASE / "questions-200.json").read_text())
    assert len(combined) == 200
    assert len({(r["course"], r["id"]) for r in combined}) == 200
    for name in COURSES:
        expected = check(name)[0]
        actual = [{k: row[k] for k in expected[0]} for row in combined if row["course"] == name]
        assert actual == expected
