"""A topic with three modules: one a lecturer wrote, one they edited, one made without sources."""
import json
import re
import uuid

from sqlalchemy import select

from app.db import SessionLocal
from app.models import ComponentType, Module, ModuleComponent, Question
from tests.integration.test_studies import client, create_study, human_packet, load, world  # noqa: F401


def written(**changes):
    packet = human_packet()
    return {k: packet[k] for k in ("slides", "examples", "quiz", "practice")} | {"content_markdown": "My own words"} | changes


def edit(world):  # noqa: F811
    """The lecturer changed the content and the quiz question, as the module page saves it."""
    with SessionLocal() as db:
        module = db.get(Module, world["rag"])
        for component in module.components:
            if component.type == ComponentType.content:
                component.content = {"markdown": "Edited", "ai_original": component.content}
            if component.type == ComponentType.quiz:
                question = component.questions[0]
                component.content = {"ai_original": {"content": {}, "questions": [{
                    "id": str(question.id), "position": 0, "stem": question.stem, "choices": question.choices,
                    "answer_key": question.answer_key, "explanation": question.explanation}]}}
                question.stem = "Edited question?"
                question.explanation = "Edited reason"
        db.commit()


def by_group(response):
    return {i["group"]: i for i in response.json()}


def test_reviewed_pair_holds_the_lecturers_edits_and_the_control_as_generated(world):  # noqa: F811
    edit(world)
    first, second = create_study(world), create_study(world)
    draft = by_group(load(world, first, module_ids=[str(world["rag"])]))
    response = client.post(f"/studies/{second}/pairs", headers=world["headers"],
                           json={"module_id": str(world["rag"]), "reviewed": True})
    assert response.status_code == 201, response.text
    reviewed = by_group(response)
    assert draft["rag_llm"]["reviewed"] is False and reviewed["rag_llm"]["reviewed"] is True
    assert draft["rag_llm"]["packet"]["content_markdown"] == "X is a concept"
    assert draft["rag_llm"]["packet"]["quiz"][0]["stem"] == "What is X?"
    assert reviewed["rag_llm"]["packet"]["content_markdown"] == "Edited"
    assert reviewed["rag_llm"]["packet"]["quiz"][0]["stem"] == "Edited question?"
    assert reviewed["rag_llm"]["packet"]["quiz"][0]["explanation"] == "Edited reason"
    assert reviewed["llm_no_rag"]["reviewed"] is False
    assert reviewed["llm_no_rag"]["packet"]["content_markdown"] == "X is a concept"


def test_edited_explanation_reaches_the_reviewed_packet(world):  # noqa: F811
    with SessionLocal() as db:
        items = [{"component": "quiz", "position": 0, "explanation_text": "Edited on its own"}]
        db.add(ModuleComponent(module_id=world["rag"], type=ComponentType.explanation,
                               content={"items": items, "ai_original": {"items": []}}))
        db.commit()
    packet = by_group(load(world, create_study(world), module_ids=[str(world["rag"])], reviewed=True))["rag_llm"]["packet"]
    assert packet["quiz"][0]["explanation"] == "Edited on its own"


def test_authored_module_joins_its_topic_on_the_same_terms(world):  # noqa: F811
    sid = create_study(world)
    pair = str(world["rag"])
    load(world, sid, module_ids=[pair])
    response = load(world, sid, authored_packets=[{"pair_id": pair, "content": {
        **written(), "topic": "Mine", "source_chunks": ["Mine"]}}])
    assert response.status_code == 201, response.text
    items = by_group(response)
    assert {i["pair_id"] for i in items.values()} == {pair} and len(items) == 3
    human, rag = items["human"]["packet"], items["rag_llm"]["packet"]
    assert human["content_markdown"] == "My own words"
    for shared in ("topic", "learning_objective", "sub_objectives", "bloom_level", "source_chunks"):
        assert human[shared] == rag[shared]
    # Given to raters as one unit, and shown under one code in the results.
    assigned = client.put(f"/studies/{sid}/raters", headers=world["headers"], json={
        "emails": [], "assignments": {}})
    assert assigned.status_code == 200
    results = client.get(f"/studies/{sid}/results", headers=world["headers"]).json()
    assert len({i["pair_code"] for i in results["items"]}) == 1 and results["unpaired"] == []

    again = load(world, sid, authored_packets=[{"pair_id": pair, "content": written()}])
    assert again.status_code == 409
    # Taking the topic out takes all three.
    left = client.delete(f"/studies/{sid}/items/{items['human']['id']}", headers=world["headers"])
    assert left.json() == []


def test_authored_module_needs_its_topic_and_complete_content(world):  # noqa: F811
    sid = create_study(world)
    assert load(world, sid, authored_packets=[{"pair_id": str(world["rag"]), "content": written()}]).status_code == 404
    load(world, sid, module_ids=[str(world["rag"])])
    for bad in (written(content_markdown=" "), written(slides=[]), written(quiz=[]),
                written(practice={**human_packet()["practice"], "correct_index": 9})):
        assert load(world, sid, authored_packets=[{"pair_id": str(world["rag"]), "content": bad}]).status_code == 422


def test_lecturer_form_gives_the_task_but_not_the_generated_text(world):  # noqa: F811
    sid = create_study(world)
    with SessionLocal() as db:
        module = db.get(Module, world["rag"])
        module.title = "Topic </script><b>"
        module.generation_timings = {"total_seconds": 61.5}
        next(c for c in module.components if c.type == ComponentType.content).content = {"markdown": "GENERATED TEXT"}
        quiz = next(c for c in module.components if c.type == ComponentType.quiz)
        db.scalar(select(Question).where(Question.component_id == quiz.id)).stem = "GENERATED QUESTION"
        db.commit()
    path = f"/studies/{sid}/candidates/{world['rag']}/form"
    author = client.get(path, headers=world["headers"], params={"mode": "author"})
    assert author.status_code == 200 and author.headers["content-disposition"].startswith("attachment")
    assert "GENERATED" not in author.text and "Topic </script>" not in author.text
    brief = json.loads(re.search(r"const brief = (.*)", author.text)[1])
    assert brief["pair_id"] == str(world["rag"]) and brief["sources"] == ["X is a concept"]
    assert (brief["questions"], brief["choices"], brief["generation_seconds"]) == (1, 2, None)
    review = client.get(path, headers=world["headers"], params={"mode": "review"})
    brief = json.loads(re.search(r"const brief = (.*)", review.text)[1])
    assert brief["generation_seconds"] == 61.5 and brief["sources"] == []

    assert client.get(path, headers=world["teacher_headers"], params={"mode": "author"}).status_code == 404
    assert client.get(path, headers=world["headers"], params={"mode": "other"}).status_code == 422
    for module_id, status in ((world["control"], 422), (uuid.uuid4(), 404)):
        assert client.get(f"/studies/{sid}/candidates/{module_id}/form", headers=world["headers"],
                          params={"mode": "author"}).status_code == status
