import pytest

from scripts.summarize_r9_modules import COMPONENTS, JUDGE, STAGES, metrics, validate


@pytest.fixture
def pair():
    return [
        {
            "packet": "source",
            "generator": alias,
            "components": sorted(COMPONENTS),
            "stage": "complete",
            "items": [{"name": "quiz.1.explanation", "ok": False}, {"name": "content.1", "ok": True}],
            "chapters": 2,
            "seconds": dict.fromkeys(STAGES, 1),
            "content_block": alias == "claude-fast",
            "question_blocks": 0,
            "jev": [200],
            "calls": [
                {"alias": model, "model": model, "stage": stage, "status": 200, "usd": 0.1}
                for model, stage in [(alias, "generate"), (judge, "review")]
            ],
        }
        for alias, judge in JUDGE.items()
    ]


def test_warnings_are_distinct_from_publish_blocks_and_retries_count(pair):
    pair[0]["calls"].append(pair[0]["calls"][-1].copy())
    validate(pair, ["source"])
    summary = metrics(pair)
    assert summary["flagged_modules"] == 2
    assert summary["blocked_modules"] == summary["flagged_unblocked"] == 1
    assert summary["all_items"] == {"warnings": 2, "items": 4}
    assert summary["by_kind"]["explanation"] == {"warnings": 2, "items": 2}
    assert summary["openrouter_usd"]["review"] == 0.3
    assert summary["p50_total_seconds"] == 4


def test_incomplete_or_duplicate_pair(pair):
    for records in (pair[:1], pair + pair):
        with pytest.raises(ValueError):
            validate(records, ["source"])


def test_refuse_partial_or_misrouted_data(pair):
    with pytest.raises(ValueError, match="Incomplete"):
        validate([pair[0], {**pair[1], "components": []}], ["source"])
    pair[0]["calls"][1]["usd"] = None
    with pytest.raises(ValueError, match="charge"):
        validate(pair, ["source"])
    pair[0]["calls"][1]["alias"] = pair[0]["generator"]
    with pytest.raises(ValueError, match="Wrong model"):
        validate(pair, ["source"])


def test_resume_skips_completed_and_stopped_jobs(tmp_path):
    from scripts.measure_r9_modules import run

    output = tmp_path / "module.json"
    stop = tmp_path / "stop"
    args = (None, None, None, None, output, stop)
    stop.touch()
    assert run(args) is None
    assert not output.exists()
    output.write_text('{"stage":"complete"}')
    assert run((*args[:-1], tmp_path / "active")) is None
    assert output.read_text() == '{"stage":"complete"}'


def test_worker_returns_serializable_failure_without_secrets(monkeypatch, tmp_path):
    from scripts import measure_r9_modules

    def fail(*args):
        raise RuntimeError("private payload")

    monkeypatch.setattr(measure_r9_modules, "measure_module", fail)
    assert (
        measure_r9_modules.run((None, None, None, None, tmp_path / "lesson.json", None))
        == "lesson.json failed (RuntimeError)"
    )


def test_saved_warning_can_be_judged_without_the_database():
    from scripts.measure_r9_modules import saved_item

    verdict = {"name": "content.1", "ok": False, "context": "", "text": "Một ý", "reason": "Thiếu nguồn",
               "source": {"label": "Đoạn 3", "text": "nguồn", "number": 3}}
    assert saved_item(verdict) == {"name": "content.1", "ok": False, "context": "", "text": "Một ý",
                                   "reason": "Thiếu nguồn", "source": 3}
    assert saved_item({**verdict, "source": None})["source"] is None
