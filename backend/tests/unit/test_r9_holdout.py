from collections import Counter

import pytest

from app.generation.module_review import review_text
from scripts.r9_holdout import CLAUDE, JUDGE, batches, items, payload, run


def test_explanations_and_question_context_are_blind_and_paired():
    rows = items()
    assert len({row["id"] for row in rows}) == len({row["stem"] for row in rows}) == 100
    assert len({row["explanation"] for row in rows}) == 100
    assert Counter(row["source"] for row in rows).most_common()[0][1] == 4
    assert Counter((row["kind"], row["label"] == "supported") for row in rows) == {
        (kind, ok): 25 for kind in ("quiz", "practice") for ok in (True, False)}
    assert sum(row["citation"] != "none" for row in rows) == 50
    assert sum(row["label"] == "bad_reason" for row in rows) == 18
    for group, sources in batches(rows):
        assert len(set(sources)) == len(group) == 4
        original = payload(group, sources, False)
        processed = payload(group, sources, True)
        assert set(original) == {"sources", "targets"}
        assert original["sources"] == processed["sources"]
        for i, row in enumerate(group, 1):
            target = original["targets"][i]
            assert set(target) == {"context", "explanation"}
            assert set(target["context"]) == {"stem", "choices", "selected"}
            assert target["context"] == processed["targets"][i]["context"]
            assert row["selected"] in row["choices"] and len(set(row["choices"])) == 3


def test_patch_preserves_all_unmarked_explanations():
    rows = items()
    assert {r["id"] for r in rows if r["processed"] != review_text(r["explanation"])} == {"T11.3", "T11.4"}
    for row in rows:
        if row["citation"] == "none":
            assert review_text(row["explanation"]) == row["explanation"]


@pytest.mark.parametrize("patched", [False, True])
def test_replay_original_and_post_hoc_scores(patched):
    scores = run(patched=patched)
    assert set(scores[CLAUDE]["errors"]["cleaned"]) == {"T13.2", "T14.4"}
    assert scores[JUDGE]["errors"]["cleaned"] == ["T05.4"]
    for model in (CLAUDE, JUDGE):
        assert scores[model]["accuracy_delta_pp"] == 3
        assert scores[model]["all"]["fixed"] == 3
        assert scores[model]["all"]["regressed"] == 0
