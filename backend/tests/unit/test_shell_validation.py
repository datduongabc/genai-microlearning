import json

from scripts.shell_validation import ROOT, load, replay


def test_held_out_course_manifest():
    questions, manifest, digest = load()
    assert len(questions) == 40
    assert sum(len(q["required"]) == 2 for q in questions) == 30
    assert len(manifest) == len(set(manifest.values())) == 146
    assert all(set(q["required"]) <= manifest.keys() for q in questions)
    assert digest == "15790e3caf04acde2eeb9e39e839bd95345382356f5b4ea4494a2e2e4aa4dd2a"


def test_held_out_rank_replay():
    result = replay()
    assert json.loads(json.dumps(result)) == json.loads((ROOT / "comparison.json").read_text())
    for key, ids in result["rankings"]["interleave"].items():
        assert len(set(ids)) == 30
        assert set(ids) == set(result["rankings"]["jev"][key])
