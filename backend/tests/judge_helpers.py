"""Synthetic model catalog and evaluation packets shared by judge tests."""
from app.generation.evaluation import (
    DimensionScore,
    ExampleInput,
    ModuleContentInput,
    ModuleEvaluation,
    QuizQuestionInput,
    SlideInput,
)

GATEWAY = [
    {"model_name": "openai-fast", "litellm_params": {"model": "openrouter/openai/gpt-6-luna"}},
    {"model_name": "deepseek-flash", "litellm_params": {"model": "openrouter/deepseek/deepseek-v4.1-flash"},
     "model_info": {"max_input_tokens": 128000}},
    {"model_name": "gemini-flash", "litellm_params": {"model": "openrouter/google/gemini-3.8-flash"}},
    {"model_name": "claude-fast", "litellm_params": {"model": "openrouter/anthropic/claude-haiku-5.5"}},
]


def _packet() -> ModuleContentInput:
    question = QuizQuestionInput(stem="Hỏi", choices=["A", "B", "C", "D"], correct_index=1, explanation="Vì B")
    return ModuleContentInput(
        anon_id="", topic="Chủ đề", bloom_level="understand", learning_objective="Giải thích X.",
        sub_objectives=["x"], content_markdown="## X", slides=[SlideInput(title="T", bullets=["b"])],
        examples=[ExampleInput(context="c", analysis="a")], quiz=[question], practice=question,
        source_chunks=["Nguồn."],
    )



def _evaluation(anon_id: str, score: int = 4) -> ModuleEvaluation:
    dim = DimensionScore(score=score, justification="ổn")
    return ModuleEvaluation(
        anon_id=anon_id, accuracy=dim, completeness=dim, consistency=dim, hallucination_score=dim,
        slide_quality=dim, quiz_quality=dim, bloom_fidelity=dim, query_alignment=dim, examples_feedback=dim,
        # _packet() has one quiz question and the practice question; no flaw, so quiz_quality is 5.
        quiz_flaws=[{"question": 1, "flaws": []}, {"question": 2, "flaws": []}], overall_notes="",
    )
