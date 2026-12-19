"""Kết quả quiz và ôn tập tổng hợp cho giảng viên."""

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db import get_db

router = APIRouter(tags=["class-results"], dependencies=[Depends(get_current_user)])


def _weak_question(stats: dict | None) -> bool:
    return stats is not None and 2 * stats["wrong"] >= stats["students"]


def _concepts(row) -> list[dict]:
    quiz = row.quiz or {}
    progress = row.progress or {}
    review = {}
    for question in row.review or []:
        review.setdefault(question["target"], []).append({
            "id": question["id"], "stem": question["stem"], "stats": question["stats"],
            "weak": _weak_question(question["stats"]),
        })

    concepts = []
    for target in quiz.keys() | review.keys():
        quiz_part = quiz.get(target)
        stats = progress.get(target, {"finished": None, "recovered": None})
        finished = stats["finished"]
        concepts.append({
            "target": target,
            "weak": (quiz_part is not None and _weak_question(quiz_part["stats"]))
            or (finished is not None and 2 * finished["mastered"] < finished["students"]),
            "quiz": quiz_part,
            "review": {**stats, "questions": review[target]} if target in review else None,
        })
    order = {target: index for index, target in enumerate(dict.fromkeys(row.sub_objectives or []))}
    return sorted(concepts, key=lambda c: (not c["weak"], order.get(c["target"], len(order)), c["target"]))


@router.get("/courses/{course_id}/class-results")
def class_results(course_id: uuid.UUID, db: Session = Depends(get_db)):
    rows = db.execute(text("SELECT * FROM course_class_results(:course_id)"), {"course_id": course_id}).all()
    if not rows:
        raise HTTPException(status_code=404, detail="Không tìm thấy khóa học.")

    modules = []
    for row in rows:
        if row.module_id is None:
            continue
        concepts = _concepts(row)
        modules.append({
            "id": row.module_id,
            "title": row.title,
            "document": {"id": row.document_id, "filename": row.filename},
            "has_review_set": row.has_review_set,
            "weak_count": sum(concept["weak"] for concept in concepts),
            "concepts": concepts,
        })
    modules.sort(key=lambda module: (-module["weak_count"], module["title"], module["id"]))
    return {"min_students": rows[0].min_students, "modules": modules}
