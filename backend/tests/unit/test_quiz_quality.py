"""Quiz gate regressions: no provider or database calls."""

import hashlib
import json
import subprocess
import sys
import tomllib
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.generation import common, content
from app.generation import module_generation_pipeline as pipeline
from app.generation import quiz_graph as quiz
from app.generation.example import Example, ExampleOutput
from app.generation.objective import LearningObjective
from app.generation.quiz_references import quiz_text_for_readers
from app.models import ComponentType, Job, JobStatus
from app.retrieval.search import ChunkScope

LO = LearningObjective(bloom_level="understand", verb="explain", objective_text="Explain OOP",
                       sub_objectives=["Define abstraction", "Compare inheritance and encapsulation"])


def question(**updates):
    return quiz.QuizQuestion(
        common_misconceptions=["m1", "m2", "m3"], stem="Which describes abstraction?",
        reasoning="Compare the options with S1.",
        choices=["Hide implementation details", "Derive a class from a parent",
                 "Bundle state with operations", "Dispatch by runtime object type"],
        correct_index=0, explanation="Abstraction hides implementation details.",
    ).model_copy(update=updates)


def review(**updates):
    return {
        "groundedness_pass": True, "groundedness_reason": "S1 supports the key",
        "explanation_groundedness_pass": True, "explanation_groundedness_reason": "S1 supports the explanation",
        "answerability_pass": True, "answerability_reason": "One key",
        "bloom_level_pass": True, "bloom_level_reason": "Matches the target",
        "wording_pass": True, "wording_reason": "No clue",
        "option_checks": [
            {"is_correct": i == 0, "distinct_pass": True, "plausible_pass": True,
             "reason": "Supported by S1" if i == 0 else "Plausible confusion, wrong for this stem"}
            for i in range(4)
        ], **updates,
    }


def answer(schema, data):
    """The fields of one review that this call's schema asks for: the blind and the keyed half."""
    return schema(**{k: v for k, v in data.items() if k in schema.model_fields})


@pytest.mark.parametrize("choices,fragment", [
    (["  CAFE\u0301! ", "café", "Runtime dispatch", "Class inheritance"], "trùng"),
    (["Hide implementation details behind an interface",
      "Hide implementation detail behind an interface", "Runtime dispatch", "Class inheritance"], "trùng"),
    (["A", "B", " ", "D"], "rỗng"),
])
def test_duplicate_near_duplicate_and_empty_options_fail(choices, fragment):
    assert any(fragment in issue for issue in quiz._syntax_iwf_check(question(choices=choices)))


@pytest.mark.parametrize("key", [-1, 4])
def test_invalid_key_is_reported_without_indexing_it(key):
    result = quiz._verify_question(question(correct_index=key), LO, "S1", False)
    assert not result.syntax_pass


@pytest.mark.parametrize("first,second", [
    ("The lock permits read access to the file", "The lock does not permit read access to the file"),
    ("The task completes after exactly 10 clock cycles", "The task completes after exactly 11 clock cycles"),
    ("The loop continues while index <= maximum value", "The loop continues while index >= maximum value"),
])
def test_meaningful_option_differences_are_not_near_duplicates(first, second):
    q = question(choices=[first, second,
                          "Readers wait until the writer has finished",
                          "Writers share a single exclusive file handle"])
    assert quiz._syntax_iwf_check(q) == []


def test_moderately_long_key_giveaway_is_caught():
    q = question(choices=["Hide implementation details behind a public interface",
                          "Derive a class from its parent", "Bundle object state and methods",
                          "Dispatch by the runtime type"])
    assert quiz._syntax_iwf_check(q)


def test_generation_retries_when_a_learner_field_exposes_internal_source_labels(monkeypatch):
    bad = question(explanation="According to S1, abstraction hides implementation details.")
    calls = []

    def model(prompt, schema, **kwargs):
        assert schema is quiz.QuizQuestion
        calls.append((prompt, kwargs["system_instruction"]))
        return bad if len(calls) == 1 else question()

    monkeypatch.setattr(quiz, "complete_structured", model)
    monkeypatch.setattr(quiz, "retrieve", lambda *args, **kwargs: [])

    result = quiz.generate_quiz_question(None, uuid.uuid4(), "Abstraction", LO, self_check=False)

    assert len(calls) == 2
    assert "stem" in calls[1][0] and "explanation" in calls[1][0]
    assert result["passed"] and result["question"].explanation == question().explanation
    assert "S1" in result["question"].reasoning


def test_questions_keep_technical_identifiers_when_hiding_source_references():
    stem = "Which state follows S1 when f(S1) returns \'S2\'?"
    choices = ["S1", "S2", "S3", "S4"]
    explanation = "According to S2, use `arr[S1]` and $S1=S2$ for the transition."

    cleaned = quiz_text_for_readers(stem, choices, explanation)

    assert cleaned == (stem, choices, "Use `arr[S1]` and $S1=S2$ for the transition.")
    assert quiz_text_for_readers(*cleaned) == cleaned


def test_generation_hides_labels_on_a_failed_question_even_after_retries_run_out(monkeypatch):
    bad = question(stem="As described in S1, which is abstraction?", explanation="According to S2, it hides details.")
    monkeypatch.setattr(quiz, "complete_structured", lambda *args, **kwargs: bad)
    monkeypatch.setattr(quiz, "retrieve", lambda *args, **kwargs: [])

    result = quiz.generate_quiz_question(None, uuid.uuid4(), "Abstraction", LO, self_check=False)

    assert not result["passed"]
    assert "S1" not in result["question"].stem and "S2" not in result["question"].explanation
    assert "S1" in result["question"].reasoning


@pytest.mark.parametrize("extreme", [
    "Giai cấp vô sản phát triển hoàn toàn độc lập với phương thức sản xuất",
    "Mác không kế thừa bất kỳ tư tưởng nào của người đi trước",
    "Tác phẩm chỉ bàn về kinh tế thuần túy",
])
def test_extreme_wording_found_by_the_rubric_judges_is_caught(extreme):
    """Distractors of the 2026-11-08 modules that both judges said were eliminated without knowing the lesson."""
    q = question(choices=["Hide implementation details", extreme, "Bundle state with operations",
                          "Dispatch by runtime object type"])

    assert any("tuyệt đối" in issue for issue in quiz._syntax_iwf_check(q))


def test_strict_review_requires_all_four_option_verdicts():
    with pytest.raises(ValidationError):
        answer(quiz.OptionReview, review(option_checks=[]))
    with pytest.raises(ValidationError):
        answer(quiz.OptionReview, review(wording_pass="true"))


@pytest.mark.parametrize("defect", ["two_correct", "wrong_key", "paraphrase", "trivial", "wording", "bloom", "source"])
def test_semantic_failures_override_an_overall_pass(monkeypatch, defect):
    data = review()
    if defect == "two_correct":
        data["option_checks"][3]["is_correct"] = True
    elif defect == "wrong_key":
        data["option_checks"][0]["is_correct"] = False
        data["option_checks"][1]["is_correct"] = True
    elif defect in ("paraphrase", "trivial"):
        data["option_checks"][2]["distinct_pass" if defect == "paraphrase" else "plausible_pass"] = False
    else:
        field = {"wording": "wording", "bloom": "bloom_level", "source": "groundedness"}[defect]
        data[f"{field}_pass"] = False
        data[f"{field}_reason"] = defect
    monkeypatch.setattr(quiz, "complete_structured", lambda prompt, schema, **kw: answer(schema, data))
    result = quiz._verify_question(question(), LO, "S1", True)
    assert quiz.failed_criteria(result, quiz.QUESTION_CRITERIA)


def test_option_reasons_name_options_by_text_so_shuffling_keeps_them_right(monkeypatch):
    """The lecturer reads these reasons beside the shuffled A-D; positions from before the shuffle misled."""
    data = review()
    data["option_checks"][3]["is_correct"] = True
    data["option_checks"][2]["plausible_pass"] = False
    monkeypatch.setattr(quiz, "complete_structured", lambda prompt, schema, **kw: answer(schema, data))
    q = question()
    result = quiz._verify_question(q, LO, "S1", True)
    shuffled = quiz.shuffled_choices(q)

    assert result.answerability_reason.startswith(
        "Đáp án đã chọn: «Hide implementation details»; có thể đúng: "
        "«Hide implementation details», «Dispatch by runtime object type».")
    assert result.distractors_reason.startswith("«Bundle state with operations»: ")
    assert "Key=" not in result.answerability_reason
    assert shuffled.choices[shuffled.correct_index] == "Hide implementation details"


@pytest.mark.parametrize("flaw", ["Loại được ngay vì nói về chủ đề khác", ""])
def test_a_weak_distractor_is_reported_by_its_flaw_not_by_why_it_is_wrong(monkeypatch, flaw):
    data = review()
    data["option_checks"][2].update(plausible_pass=False, flaw=flaw)
    monkeypatch.setattr(quiz, "complete_structured", lambda prompt, schema, **kw: answer(schema, data))
    result = quiz._verify_question(question(), LO, "S1", "quiz", True)
    # The model may leave the flaw out; the lecturer then still gets its other reason.
    assert result.distractors_reason == f"«Bundle state with operations»: {flaw or data['option_checks'][2]['reason']}"


@pytest.mark.parametrize("repair", [True, False])
def test_only_the_failed_question_is_regenerated_once(monkeypatch, repair):
    fixture = json.loads((Path(__file__).parent / "fixtures" / "two_correct_abstraction.json").read_text())
    bad = question(**fixture)
    generated = []
    checked = []
    reviews = []

    def model(prompt, schema, **kwargs):
        if schema is quiz.QuizQuestion:
            generated.append(prompt)
            return bad if len(generated) == 2 or (not repair and len(generated) == 3) else question(stem=f"Q{len(generated)}")
        data = review()
        if schema is quiz.OptionReview:
            reviews.append(prompt)
            if len(reviews) == 2 or (not repair and len(reviews) == 3):
                data["option_checks"][0]["is_correct"] = False
                data["option_checks"][2]["is_correct"] = True
                data["option_checks"][3]["is_correct"] = True
                data["option_checks"][3]["reason"] = "D also describes abstraction"
        else:
            checked.append(prompt)
        return answer(schema, data)

    monkeypatch.setattr(quiz, "complete_structured", model)
    monkeypatch.setattr(quiz, "retrieve", lambda *a, **kw: [])
    asked = pipeline._generate_questions(None, SimpleNamespace(course_id=uuid.uuid4()), LO, "OOP", None)
    assert len(generated) == len(checked) == 4  # three targets, only the middle one retried
    assert [a.state["correction_retry_count"] for a in asked] == [0, 1, 0]
    assert asked[1].state["passed"] is repair
    assert "D also describes abstraction" in generated[2]
    assert "Compare inheritance and encapsulation" in checked[1]
    if not repair:
        assert "D also describes abstraction" in asked[1].state["fail_reason"]


def test_exhausted_failure_still_completes_the_generation_job_with_its_module(monkeypatch):
    job = SimpleNamespace(id=uuid.uuid4(), document_id=uuid.uuid4(), payload={}, status=JobStatus.running, checkpoint=None)
    module = SimpleNamespace(id=uuid.uuid4(), components=[SimpleNamespace(
        type=ComponentType.quiz, content={"questions": [{"passed": False, "fail_reason": "C and D are correct"}]})])

    class DB:
        def get(self, model, pk):
            return job if model is Job else SimpleNamespace(raw_text="source")

        def commit(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(pipeline, "WorkerSessionLocal", DB)
    monkeypatch.setattr(pipeline, "hold", lambda session, held: held)
    monkeypatch.setattr(pipeline, "run_module_generation",
                        lambda db, *a, before_save, **kw: before_save(db, module) or module)
    pipeline.run_module_generation_step(job)
    assert job.status is JobStatus.done
    assert job.module_id == module.id


def test_the_blind_review_never_sees_the_key_reasoning_or_explanation(monkeypatch):
    """A reviewer shown the generator's answer and its reasoning tends to agree with it."""
    prompts = {}

    def model(prompt, schema, **kwargs):
        prompts[schema] = prompt
        return answer(schema, review())

    monkeypatch.setattr(quiz, "complete_structured", model)
    q = question(reasoning="SECRET-REASONING", explanation="SECRET-EXPLANATION")
    quiz._verify_question(q, LO, "S1", True)

    blind = prompts[quiz.OptionReview]
    assert all(choice in blind for choice in q.choices)
    assert "SECRET" not in blind and "correct_index" not in blind
    assert "SECRET-EXPLANATION" in prompts[quiz.GroundednessAnswerabilityCheck]


@pytest.mark.parametrize("updates,fragment", [
    ({"stem": "Phát biểu nào sau đây KHÔNG đúng về trừu tượng hóa?"}, "phủ định"),
    ({"stem": "Which statement about abstraction is false?"}, "phủ định"),
    ({"stem": "Abstraction ___ the details of an implementation."}, "bỏ trống"),
    ({"explanation": "Phương án A đúng vì S1 nói vậy."}, "số thứ tự"),
    ({"choices": ["Hide implementation details", "All of the above", "Bundle state", "Dispatch by type"]}, "gộp"),
    ({"choices": ["Hide implementation details", "Sometimes derive a class", "Bundle state", "Dispatch by type"]}, "mơ hồ"),
])
def test_pattern_item_writing_flaws_are_caught(updates, fragment):
    assert any(fragment in issue for issue in quiz._syntax_iwf_check(question(**updates)))


@pytest.mark.parametrize("stem", [
    "Hàm chi phí đo lường mức độ sai sót tổng thể của mô hình bằng cách nào?",
    "Điểm khác biệt nào làm cho đồ thị của dãy số không phải là một đường liền nét?",
])
def test_ordinary_wording_is_not_taken_for_a_negative_stem(stem):
    """Two stored stems that a looser pattern flagged: "sai sót" and "không phải là" belong to the content."""
    assert quiz._syntax_iwf_check(question(stem=stem)) == []


def test_a_key_a_little_longer_than_the_longest_distractor_but_far_above_the_others_is_caught():
    """Lengths of a stored question: the key is 1.15 times the longest distractor, 1.35 times the median."""
    q = question(choices=["k" * 177, "a" * 154, "b" * 131, "c" * 134])
    assert any("dài vượt trội" in issue for issue in quiz._syntax_iwf_check(q))


def test_shuffling_keeps_the_key_and_is_stable():
    q = question(choices=["key", "d1", "d2", "d3"], correct_index=0)
    once, twice = quiz.shuffled_choices(q), quiz.shuffled_choices(q)
    assert once == twice and sorted(once.choices) == sorted(q.choices)
    assert once.choices[once.correct_index] == "key"


def test_the_key_lands_in_every_position_across_questions():
    positions = {quiz.shuffled_choices(question(stem=f"Q{i}", choices=["key", "d1", "d2", "d3"], correct_index=0))
                 .correct_index for i in range(40)}
    assert positions == {0, 1, 2, 3}


@pytest.mark.parametrize("longest,expected", [(1, False), (2, True)])
def test_two_long_keys_in_four_questions_trigger_a_rewrite(longest, expected):
    long_key = question(choices=["k" * 40, "a" * 30, "b" * 30, "c" * 30])
    short_key = question(choices=["k" * 30, "a" * 40, "b" * 30, "c" * 30])
    questions = [long_key] * longest + [short_key] * (4 - longest)
    assert (quiz.question_to_rebalance(questions) is not None) is expected


# --- generate_quiz_question retry/grounding/retrieval flow & schema invariants --------------------

BACKEND_ROOT = Path(__file__).resolve().parents[2]
GRAPH_LO = LearningObjective(
    bloom_level="understand",
    verb="giải thích",
    objective_text="Giải thích khái niệm",
    sub_objectives=["Nêu định nghĩa", "Phân biệt hai trường hợp", "Giải thích vai trò"],
)
BALANCED = quiz.QuizQuestion(
    common_misconceptions=["m1", "m2", "m3"],
    stem="Hỏi",
    reasoning="r",
    choices=["pa một", "pa hai", "pa ba", "pa bốn"],
    correct_index=1,
    explanation="lời giải",
)
ABSOLUTE = BALANCED.model_copy(update={"choices": ["luôn luôn", "pa hai", "pa ba", "pa bốn"]})
def _graph_review():
    return review(option_checks=[
        {"is_correct": i == 1, "distinct_pass": True, "plausible_pass": True,
         "reason": "Supported by S1" if i == 1 else "Plausible confusion, wrong for this stem"}
        for i in range(4)
    ])


GRAPH_PASS = answer(quiz.GroundednessAnswerabilityCheck, _graph_review())
UNGROUNDED = GRAPH_PASS.model_copy(update={"groundedness_pass": False, "groundedness_reason": "ngoài nguồn"})


class FakeQuizModel:
    def __init__(self, questions=(BALANCED,), checks=(GRAPH_PASS,)):
        self.answers = {quiz.QuizQuestion: list(questions), quiz.GroundednessAnswerabilityCheck: list(checks)}
        self.calls: list[tuple[str, str]] = []
        self.blind_reviews: list[str] = []

    def __call__(self, prompt, response_model, system_instruction=None, **kwargs):
        if response_model is quiz.OptionReview:
            self.blind_reviews.append(prompt)
            return answer(quiz.OptionReview, _graph_review())
        self.calls.append((response_model.__name__, prompt))
        queue = self.answers[response_model]
        return queue.pop(0) if len(queue) > 1 else queue[0]

    def names(self):
        return [name for name, _ in self.calls]

    def question_prompts(self):
        return [prompt for name, prompt in self.calls if name == "QuizQuestion"]


@pytest.fixture
def searches(monkeypatch):
    seen = []

    def fake_retrieve(db, course_id, query, top_k=8, scope=None, **kwargs):
        seen.append({"query": query, "top_k": top_k, "scope": scope, **kwargs})
        return []

    monkeypatch.setattr(quiz, "retrieve", fake_retrieve)
    return seen


def _use_quiz_model(monkeypatch, model):
    monkeypatch.setattr(quiz, "complete_structured", model)
    return model


def test_a_question_that_passes_its_check_is_generated_once(monkeypatch, searches):
    model = _use_quiz_model(monkeypatch, FakeQuizModel())

    result = quiz.generate_quiz_question(None, uuid.uuid4(), "Nêu định nghĩa", GRAPH_LO)

    assert model.names() == ["QuizQuestion", "GroundednessAnswerabilityCheck"]
    assert result["passed"] is True and result["fail_reason"] is None
    assert result["correction_retry_count"] == 0
    assert result["question"] == BALANCED


def test_a_question_that_fails_is_regenerated_exactly_once_with_the_reason(monkeypatch, searches):
    model = _use_quiz_model(monkeypatch, FakeQuizModel(checks=[UNGROUNDED]))

    result = quiz.generate_quiz_question(None, uuid.uuid4(), "Nêu định nghĩa", GRAPH_LO)

    assert common.MAX_CORRECTION_RETRY == 1
    assert model.names() == ["QuizQuestion", "GroundednessAnswerabilityCheck"] * 2
    assert result["passed"] is False
    assert result["fail_reason"] == "Groundedness fail: ngoài nguồn"
    assert result["correction_retry_count"] == 1
    first, second = model.question_prompts()
    assert "ngoài nguồn" not in first and "Groundedness fail: ngoài nguồn" in second


def test_a_draft_failing_the_syntax_trap_is_regenerated_before_the_model_checks_it(monkeypatch, searches):
    model = _use_quiz_model(monkeypatch, FakeQuizModel(questions=[ABSOLUTE, BALANCED]))

    result = quiz.generate_quiz_question(None, uuid.uuid4(), "Nêu định nghĩa", GRAPH_LO)

    assert model.names() == ["QuizQuestion", "QuizQuestion", "GroundednessAnswerabilityCheck"]
    assert result["passed"] is True and result["correction_retry_count"] == 1
    assert result["question"] == BALANCED
    assert "Syntax/IWF fail" in model.question_prompts()[1]


def test_the_syntax_retries_are_capped_for_the_whole_question(monkeypatch, searches):
    model = _use_quiz_model(monkeypatch, FakeQuizModel(questions=[ABSOLUTE]))

    result = quiz.generate_quiz_question(None, uuid.uuid4(), "Nêu định nghĩa", GRAPH_LO)

    assert quiz.SYNTAX_RETRY == 2
    assert model.names() == [
        "QuizQuestion", "QuizQuestion", "QuizQuestion",
        "GroundednessAnswerabilityCheck", "QuizQuestion", "GroundednessAnswerabilityCheck",
    ]
    assert result["passed"] is False and "tuyệt đối" in result["fail_reason"]


def test_a_retry_that_fails_more_criteria_than_the_first_attempt_is_dropped(monkeypatch, searches):
    worse = UNGROUNDED.model_copy(update={"bloom_level_pass": False, "bloom_level_reason": "sai cấp"})
    second = BALANCED.model_copy(update={"stem": "Hỏi lại"})
    model = _use_quiz_model(monkeypatch, FakeQuizModel(questions=[BALANCED, second], checks=[UNGROUNDED, worse]))

    result = quiz.generate_quiz_question(None, uuid.uuid4(), "Nêu định nghĩa", GRAPH_LO)

    assert model.names().count("QuizQuestion") == 2
    assert result["question"] == BALANCED
    assert result["fail_reason"] == "Groundedness fail: ngoài nguồn"
    assert result["correction_retry_count"] == 1


def test_among_drafts_failing_the_syntax_trap_the_one_with_fewest_issues_is_checked(monkeypatch, searches):
    two_issues = BALANCED.model_copy(update={"choices": ["luôn luôn", "tất cả đều đúng", "pa ba", "pa bốn"]})
    model = _use_quiz_model(monkeypatch, FakeQuizModel(questions=[ABSOLUTE, two_issues, two_issues, BALANCED]))

    result = quiz.generate_quiz_question(None, uuid.uuid4(), "Nêu định nghĩa", GRAPH_LO)

    checked = next(p for n, p in model.calls if n == "GroundednessAnswerabilityCheck")
    assert "luôn luôn" in checked and "tất cả đều" not in checked
    assert result["question"] == BALANCED


def test_each_question_retrieves_five_passages_for_what_it_asks_and_never_grades_them(monkeypatch, searches):
    model = _use_quiz_model(monkeypatch, FakeQuizModel())
    scope = ChunkScope(uuid.uuid4(), 1, 2)

    quiz.generate_quiz_question(None, uuid.uuid4(), "Nêu định nghĩa", GRAPH_LO, scope=scope)

    assert searches == [{"query": "Nêu định nghĩa", "top_k": 5, "candidate_k": 15, "scope": scope}]
    assert "RelevanceCheck" not in model.names()


@pytest.mark.parametrize("mode", ["quiz", "practice"])
def test_without_self_check_the_model_never_checks_and_the_syntax_trap_still_blocks(monkeypatch, searches, mode):
    model = _use_quiz_model(monkeypatch, FakeQuizModel(questions=[ABSOLUTE]))

    result = quiz.generate_quiz_question(None, uuid.uuid4(), "q", GRAPH_LO, mode, self_check=False)

    assert model.names() == ["QuizQuestion"] * (common.MAX_CORRECTION_RETRY + 1 + quiz.SYNTAX_RETRY)
    assert result["passed"] is False and "tuyệt đối" in result["fail_reason"]
    assert result["syntax_issues"]


def test_set_level_feedback_stays_on_the_retry_along_with_the_check_reason(monkeypatch, searches):
    model = _use_quiz_model(monkeypatch, FakeQuizModel(checks=[UNGROUNDED]))

    quiz.generate_quiz_question(None, uuid.uuid4(), "q", GRAPH_LO, feedback="đáp án đúng dài nhất")

    first, second = model.question_prompts()
    assert "đáp án đúng dài nhất" in first
    assert "đáp án đúng dài nhất" in second and "ngoài nguồn" in second


def test_content_and_questions_share_one_retry_budget_after_the_model_check():
    assert content._checked is common._checked
    assert quiz.MAX_CORRECTION_RETRY is common.MAX_CORRECTION_RETRY


def test_nothing_imports_langgraph_any_more():
    script = (
        "import importlib, pkgutil, sys, app\n"
        "for info in pkgutil.walk_packages(app.__path__, 'app.'):\n"
        "    importlib.import_module(info.name)\n"
        "print(sorted(m for m in sys.modules if m.split('.')[0] == 'langgraph'))\n"
    )
    loaded = subprocess.run(
        [sys.executable, "-c", script], cwd=BACKEND_ROOT, capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert loaded == "[]"

    dependencies = tomllib.loads((BACKEND_ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    assert not any(d.startswith("langgraph") for d in dependencies)


def _rebalance_q(choices):
    return quiz.QuizQuestion(
        common_misconceptions=["m1", "m2", "m3"],
        stem="stem",
        reasoning="reasoning",
        choices=list(choices),
        correct_index=1,
        explanation="short",
    )


def test_rebalance_ties_single_question_and_worst_index_selection():
    long_c = ("ngắn", "một đáp án đúng dài hơn hẳn mọi phương án khác", "cũng ngắn", "ngắn nữa")
    not_long = ("dài nhất trong câu này", "B", "C", "D")
    mild = ("aaaa", "bbbbb", "cccc", "dddd")
    tie = ("dài bằng nhau", "dài bằng nhau", "C", "D")

    assert quiz.question_to_rebalance([_rebalance_q(long_c), _rebalance_q(not_long)]) is None
    assert quiz.question_to_rebalance([_rebalance_q(long_c)]) is None
    assert quiz.question_to_rebalance([_rebalance_q(tie), _rebalance_q(tie)]) is None
    # Tie must not count toward margins (only 1 strictly longest in 4 -> None).
    assert quiz.question_to_rebalance([
        _rebalance_q(tie), _rebalance_q(long_c), _rebalance_q(not_long), _rebalance_q(not_long)
    ]) is None
    # Exact 25% boundary (2 of 8) stays None; 2 of 2 and 2 of 3 trigger rebalance.
    assert quiz.question_to_rebalance([_rebalance_q(long_c)] * 2 + [_rebalance_q(not_long)] * 6) is None
    assert quiz.question_to_rebalance([_rebalance_q(long_c), _rebalance_q(long_c)]) == 0
    assert quiz.question_to_rebalance([_rebalance_q(long_c), _rebalance_q(long_c), _rebalance_q(not_long)]) == 0
    assert quiz.question_to_rebalance([
        _rebalance_q(mild), _rebalance_q(not_long), _rebalance_q(long_c), _rebalance_q(mild)
    ]) == 2
    assert quiz.question_to_rebalance([
        _rebalance_q(mild), _rebalance_q(long_c), _rebalance_q(mild)
    ]) == 1


def test_syntax_and_verify_boundary_guards():
    # Dissimilar >=5-word options must not trip near-duplicate detection.
    unrelated = question(choices=[
        "First distinct option with enough tokens",
        "Alternative separate idea presented right here",
        "Another third branch in this item",
        "Final fourth distractor of normal length",
    ])
    assert quiz._syntax_iwf_check(unrelated) == []

    # Empty option must not also emit length-imbalance error.
    empty_opt = question(choices=["", "mot phuong an binh thuong", "ngan hon", "vua du"])
    assert not any("Độ dài" in issue for issue in quiz._syntax_iwf_check(empty_opt))

    # Exact 2x boundary (20 vs 10) is permitted without flagging length imbalance.
    exact_2x = question(choices=["k" * 10, "a" * 20, "b" * 10, "c" * 10])
    assert not any("Độ dài" in issue for issue in quiz._syntax_iwf_check(exact_2x))

    # Key equal to longest distractor (60 vs 60) or slightly above (50 vs 49) does not trip key-dominance.
    tie_long = question(choices=["k" * 60, "a" * 60, "b" * 40, "c" * 40])
    slightly_long = question(choices=["k" * 50, "a" * 49, "b" * 49, "c" * 49])
    assert not any("dài vượt trội" in issue for issue in quiz._syntax_iwf_check(tie_long))
    assert not any("dài vượt trội" in issue for issue in quiz._syntax_iwf_check(slightly_long))

    # Exact key-dominance threshold (75 vs 60: ratio == 1.25 and diff == 15) must flag.
    exact_dom = question(choices=["k" * 75, "a" * 60, "b" * 60, "c" * 60])
    assert any("dài vượt trội" in issue for issue in quiz._syntax_iwf_check(exact_dom))

    # Invalid correct_index returns immediately even when self_check=True without touching choices[correct_index].
    assert not quiz._verify_question(question(correct_index=4), LO, "S1", True).syntax_pass


def test_an_objective_and_examples_enforce_cardinalities():
    fields = {"bloom_level": "understand", "verb": "giải thích", "objective_text": "o"}
    assert len(LearningObjective(**fields, sub_objectives=["a", "b", "c", "d"]).sub_objectives) == 4
    for wrong in (["a"], ["a", "b", "c", "d", "e"]):
        with pytest.raises(ValidationError):
            LearningObjective(**fields, sub_objectives=wrong)

    example = Example(context="c", analysis="a")
    assert len(ExampleOutput(examples=[example] * 2).examples) == 2
    for count in (0, 1, 3):
        with pytest.raises(ValidationError):
            ExampleOutput(examples=[example] * count)


def test_explanation_without_source_support_blocks_the_question(monkeypatch):
    draft = question(explanation="Abstraction saves exactly 20 seconds.")
    calls = []

    def model(prompt, schema, **kwargs):
        calls.append(schema)
        if schema is quiz.QuizQuestion:
            return draft
        return answer(schema, review(explanation_groundedness_pass=False,
                                     explanation_groundedness_reason="The source gives no timing."))

    monkeypatch.setattr(quiz, "complete_structured", model)
    monkeypatch.setattr(quiz, "retrieve", lambda *args, **kwargs: [])
    result = quiz.generate_quiz_question(None, uuid.uuid4(), "Abstraction", LO)

    assert not result["passed"]
    assert "Explanation groundedness" in result["fail_reason"]
    assert "The source gives no timing." in result["fail_reason"]
    assert calls.count(quiz.QuizQuestion) == 2


WEAK_EXPLANATION = GRAPH_PASS.model_copy(update={
    "explanation_groundedness_pass": False, "explanation_groundedness_reason": "giải thích nhiễu ngoài nguồn"})
UNANSWERABLE = GRAPH_PASS.model_copy(update={"answerability_pass": False, "answerability_reason": "hai đáp án đúng"})


@pytest.mark.parametrize("check,blocking", [
    (WEAK_EXPLANATION, False),
    (UNGROUNDED, True),
    (UNANSWERABLE, True),
])
def test_only_a_question_whose_answer_is_wrong_blocks_the_export(monkeypatch, searches, check, blocking):
    # Measured with GPT-6 Luna (docs/measurements/2026-12-10-luna-grounding.md): 20 of 22 failed questions were
    # weak, not wrong, and every module was held back until the lecturer edited them.
    _use_quiz_model(monkeypatch, FakeQuizModel(checks=[check]))

    result = quiz.generate_quiz_question(None, uuid.uuid4(), "Nêu định nghĩa", GRAPH_LO)

    assert result["passed"] is False and result["blocking"] is blocking


def test_a_question_that_passes_blocks_nothing(monkeypatch, searches):
    _use_quiz_model(monkeypatch, FakeQuizModel())
    assert quiz.generate_quiz_question(None, uuid.uuid4(), "Nêu định nghĩa", GRAPH_LO)["blocking"] is False


@pytest.mark.parametrize("choices,correct_index", [(["A", "B", "C"], 0), (["A", "B", " ", "D"], 0)])
def test_a_question_without_four_usable_options_blocks_the_export(choices, correct_index):
    check = quiz._verify_question(question(choices=choices, correct_index=correct_index), LO, "S1", False)
    assert quiz.blocks_export(check)


@pytest.mark.parametrize("changes,blocking", [
    ({"choices": ["A", "B", " A ", "D"]}, True),
    ({"stem": "  "}, True),
    ({"choices": ["a[i]", "a(i)", "a{i}", "a<i>"]}, False),
])
def test_identical_options_or_no_stem_block_the_export(changes, blocking):
    check = quiz._verify_question(question(**changes), LO, "S1", False)
    assert quiz.blocks_export(check) is blocking


def test_a_retry_that_is_weak_but_right_is_kept_over_an_earlier_wrong_answer(monkeypatch, searches):
    weaker = WEAK_EXPLANATION.model_copy(update={"bloom_level_pass": False, "bloom_level_reason": "sai cấp"})
    second = BALANCED.model_copy(update={"stem": "Hỏi lại"})
    _use_quiz_model(monkeypatch, FakeQuizModel(questions=[BALANCED, second], checks=[UNGROUNDED, weaker]))

    result = quiz.generate_quiz_question(None, uuid.uuid4(), "Nêu định nghĩa", GRAPH_LO)

    assert result["question"] == second and result["blocking"] is False


@pytest.mark.parametrize("lesson,digest", [
    (None, "9146cab14b37dc4eb0b75801482060e83a6486fe848ab02d1cf5521e24da24b1"),
    ("Bài học về khái niệm.", "2946890264ca989c613ebed975d3446627c802367957599410af21cb862f021e"),
])
def test_prompts_without_earlier_questions_match_their_snapshot(monkeypatch, lesson, digest):
    # Snapshots of the prompts of the quiz writer and both judges, last changed on purpose for new-case analyse questions.
    calls = []
    chunk = SimpleNamespace(id=uuid.uuid4(), content="Tài liệu về khái niệm.")

    def model(prompt, schema, system_instruction, **kwargs):
        calls.append((prompt, system_instruction))
        return BALANCED if schema is quiz.QuizQuestion else answer(schema, _graph_review())

    monkeypatch.setattr(quiz, "retrieve", lambda *a, **kw: [chunk])
    monkeypatch.setattr(quiz, "complete_structured", model)
    result = quiz.generate_quiz_question(None, None, "Nêu định nghĩa", GRAPH_LO, lesson=lesson,
                                        output_language="en", custom_instructions="Dùng ví dụ ngắn.")

    assert hashlib.sha256(json.dumps(calls, ensure_ascii=False).encode()).hexdigest() == digest
    assert result["citations"] == ([str(chunk.id)] if lesson is None else [])


@pytest.mark.parametrize("mode", ["quiz", "practice"])
def test_module_question_keeps_model_call_order_on_advice(monkeypatch, searches, mode):
    calls = []
    fake = FakeQuizModel(checks=[WEAK_EXPLANATION, GRAPH_PASS])

    def model(prompt, schema, **kwargs):
        calls.append(schema)
        return fake(prompt, schema, **kwargs)

    _use_quiz_model(monkeypatch, model)
    result = quiz.generate_quiz_question(None, uuid.uuid4(), "Nêu định nghĩa", GRAPH_LO, mode=mode)

    assert result["passed"]
    assert calls == [quiz.QuizQuestion, quiz.OptionReview, quiz.GroundednessAnswerabilityCheck] * 2


def test_review_truth_prompt_is_blind_to_the_key_and_draft_order(monkeypatch):
    calls = []

    def model(prompt, schema, system_instruction):
        calls.append((prompt, system_instruction))
        assert json.loads(prompt) == {"câu hỏi": BALANCED.stem, "phương án": sorted(BALANCED.choices)}
        assert all(word not in system_instruction.lower() for word in ("key", "đáp án", "đã chọn", "nhiễu"))
        assert list(quiz.OptionTruth.model_fields) == ["reason", "verdict"]
        return schema(options=[{"reason": "Cần thêm dữ kiện", "verdict": "unsure"}] * 4)

    _use_quiz_model(monkeypatch, model)
    reordered = BALANCED.model_copy(update={
        "choices": BALANCED.choices[::-1], "correct_index": 3 - BALANCED.correct_index,
    })
    for draft in (BALANCED, reordered):
        check = quiz.QuestionCheck()
        quiz._check_distractor_truth(draft, check)
        assert quiz.failed_criteria(check, quiz.QUESTION_CRITERIA) == []
        assert not quiz.blocks_export(check)
    assert calls[0] == calls[1]


@pytest.mark.parametrize("stays_wrong", [False, True])
@pytest.mark.parametrize("criterion", ["Distractor truth", "Key truth"])
def test_review_rewrites_a_truth_fault_and_blocks_if_it_stays(monkeypatch, stays_wrong, criterion):
    true_choice = "Dùng chung tài nguyên tiến trình giúp tạo và chuyển luồng ít tốn chi phí hơn"
    draft = BALANCED.model_copy(update={
        "stem": "Vì sao thao tác với luồng có thể ít tốn chi phí hơn thao tác với tiến trình?",
        "choices": [
            true_choice,
            "Chuyển giữa các luồng cùng tiến trình có thể giữ nguyên không gian địa chỉ",
            "Mỗi luồng có bản sao riêng của toàn bộ vùng nhớ dữ liệu và mã chương trình",
            "Tạo luồng mới yêu cầu chuyển vùng nhớ của tiến trình sang một địa chỉ khác",
        ],
    })
    rewritten = draft.model_copy(update={
        "choices": ["Tạo luồng mới yêu cầu sao chép các tệp mà tiến trình đang mở", *draft.choices[1:]],
    })
    bad_choice, verdict = (
        (true_choice, "correct") if criterion == "Distractor truth"
        else (draft.choices[draft.correct_index], "incorrect")
    )
    if criterion == "Key truth":
        rewritten = draft.model_copy(update={"choices": [
            draft.choices[0], "Các luồng có thể chia sẻ vùng nhớ của tiến trình", *draft.choices[2:],
        ]})
    fake = FakeQuizModel(questions=[draft, draft if stays_wrong else rewritten])
    checked = []
    passage = "Dấu riêng của đoạn nguồn."

    def model(prompt, schema, **kwargs):
        if schema is quiz.OptionTruthReview:
            item = json.loads(prompt)
            assert item == {
                "câu hỏi": draft.stem,
                "phương án": sorted(draft.choices if not checked or stays_wrong else rewritten.choices),
            }
            assert passage not in prompt + kwargs["system_instruction"]
            checked.append(item)
            return schema(options=[
                {"reason": "Xét chi phí", "verdict": verdict if choice == bad_choice else "unsure"}
                for choice in item["phương án"]
            ])
        assert passage in prompt
        return fake(prompt, schema, **kwargs)

    _use_quiz_model(monkeypatch, model)
    result = quiz.generate_quiz_question(
        None, uuid.uuid4(), "Luồng", GRAPH_LO, review=quiz.ReviewQuestionSpec(
            link="Vai trò của luồng", facts=("Các luồng của một tiến trình chia sẻ vùng nhớ.",),
            conclusion="Luồng mới dùng chung vùng nhớ.", bloom_level=GRAPH_LO.bloom_level, material=passage,
        ),
    )

    assert len(checked) == 2
    reason = f"{criterion} fail: «{bad_choice}»: Xét chi phí"
    assert reason in fake.question_prompts()[1]
    assert result["blocking"] is stays_wrong
    assert result["passed"] is not stays_wrong
    assert result["fail_reason"] == (reason if stays_wrong else None)


def test_review_truth_maps_equal_texts_to_separate_positions(monkeypatch):
    draft = BALANCED.model_copy(update={"choices": ["C", "A", "A", "B"], "correct_index": 2})

    def model(prompt, schema, **kwargs):
        assert json.loads(prompt)["phương án"] == ["A", "A", "B", "C"]
        return schema(options=[
            {"reason": "Nhận xét thứ nhất", "verdict": "correct"},
            {"reason": "Nhận xét thứ hai", "verdict": "incorrect"},
            *[{"reason": "Cần thêm dữ kiện", "verdict": "unsure"}] * 2,
        ])

    _use_quiz_model(monkeypatch, model)
    check = quiz.QuestionCheck()
    quiz._check_distractor_truth(draft, check)
    assert quiz.failed_criteria(check, quiz.QUESTION_CRITERIA) == [
        "Distractor truth fail: «A»: Nhận xét thứ nhất",
        "Key truth fail: «A»: Nhận xét thứ hai",
    ]


@pytest.mark.parametrize("draft,writes,blocking", [
    (BALANCED, 1, False),
    (ABSOLUTE, 2, False),
    (BALANCED.model_copy(update={"choices": ["", *BALANCED.choices[1:]]}), 2, True),
])
def test_review_keeps_advice_and_only_retries_syntax_once(monkeypatch, draft, writes, blocking):
    fake = FakeQuizModel(questions=[draft], checks=[WEAK_EXPLANATION])
    truth = []

    def model(prompt, schema, **kwargs):
        if schema is quiz.OptionTruthReview:
            truth.append(prompt)
            return schema(options=[{"reason": "Cần thêm dữ kiện", "verdict": "unsure"}] * 4)
        return fake(prompt, schema, **kwargs)

    _use_quiz_model(monkeypatch, model)
    result = quiz.generate_quiz_question(
        None, uuid.uuid4(), "Luồng", GRAPH_LO, review=quiz.ReviewQuestionSpec(
            link="Vai trò của luồng", facts=("Các luồng của một tiến trình chia sẻ vùng nhớ.",),
            conclusion="Luồng mới dùng chung vùng nhớ.", bloom_level=GRAPH_LO.bloom_level, material="Đoạn nguồn.",
        ),
    )

    assert "Explanation groundedness" in result["fail_reason"]
    assert result["blocking"] is blocking
    assert len(fake.question_prompts()) == writes
    assert len(fake.blind_reviews) == 1
    assert len(truth) == (0 if blocking else 1)
