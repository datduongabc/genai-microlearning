import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, StringConstraints, model_validator
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.api.deletion import check_study_references, commit_deletion, refuse_running_jobs
from app.api.deps import authored_document_job, get_current_user, is_course_author
from app.api.media_common import require_ready
from app.api.model_alias import usable_alias as _usable_alias
from app.auth.rate_limit import limiter, user_or_address
from app.chat.service import module_edit_count
from app.citations import citation_label
from app.db import get_db
from app.export.lesson import content_review_required
from app.generation.common import OutputLanguage
from app.generation.limits import has_full_access, reserve_generations
from app.generation.module_generation_pipeline import (
    IncompleteModuleError,
    control_payload,
    generation_payload,
    generation_payload_of,
    is_control,
    learning_objective_of,
    planner_concepts,
)
from app.generation.planner import Concept
from app.generation.study_packets import (
    resolved_citations,
)
from app.jobs.failures import status_error
from app.jobs.queue import enqueue_job
from app.llm import catalog
from app.llm.gateway import using_model
from app.models import (
    ComponentType,
    Document,
    Job,
    JobStatus,
    JobType,
    Module,
    ModuleComponent,
    User,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/modules", tags=["modules"], dependencies=[Depends(get_current_user)])


class ChosenConcept(BaseModel):
    """A concept from GET /modules/concepts, as the lecturer picked it."""

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    summary: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = ""


class GenerateRequest(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def _reject_section_ids(cls, data):
        if isinstance(data, dict) and "section_ids" in data:
            raise ValueError("Sinh mô-đun theo mục đã bị gỡ bỏ: không còn nhận section_ids, mô-đun luôn sinh cho cả tài liệu.")
        return data

    # Model cho riêng lượt sinh này, ghi đè mặc định của giảng viên. Bỏ trống thì dùng
    # mặc định của họ, không có mặc định thì dùng cấu hình hệ thống.
    model_alias: str | None = None
    # Tắt vòng model tự kiểm Content và câu hỏi (thí nghiệm có/không tự kiểm cho chương đánh giá).
    self_check: bool = True
    output_language: OutputLanguage = "vi"
    custom_instructions: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""
    # False: sinh bản đối chứng không RAG (nhóm llm_no_rag) của module RAG `paired_module_id`, trên
    # đúng Learning Objective và tài liệu của nó. Model và cờ tự kiểm bỏ trống thì theo module RAG đó.
    use_retrieval: bool = True
    paired_module_id: uuid.UUID | None = None
    # The concept the module is about, picked from the planner's list. Left out, the planner's first.
    concept: ChosenConcept | None = None


def _selected_alias(body: GenerateRequest | None, current_user: User) -> str | None:
    """Alias sẽ dùng cho lượt sinh này, hoặc None nghĩa là để cấu hình hệ thống quyết định.

    Kiểm ở đây chứ không tin client: một alias lạ lọt xuống hàng đợi thì lượt sinh chạy
    mười phút rồi mới hỏng ở lệnh gọi LLM, và lỗi chẳng nói gì về việc chọn model.
    """
    alias = body.model_alias if body is not None else None
    if alias is not None:
        return _usable_alias(alias)
    alias = current_user.default_model_alias
    if alias is None:
        # Đường mặc định: không có gì để kiểm hay thử, nên không gọi gateway lúc bấm nút.
        return None
    if not catalog.is_available(alias):
        # Mặc định đã lưu có thể trỏ tới alias gateway đã bỏ (gemini-pro đổi thành
        # gemini-flash): lùi về cấu hình hệ thống, đừng chặn mọi lượt sinh bằng 422.
        return None
    return _usable_alias(alias)


def _owned_document(
    db: Session, document_id: uuid.UUID, current_user: User, *, lock: bool = False
) -> Document:
    doc = db.get(Document, document_id, with_for_update=lock)
    if doc is None or not is_course_author(db, doc.course, current_user):
        raise HTTPException(status_code=404, detail="Document not found")
    return doc


def _owned_module(db: Session, module_id: uuid.UUID, current_user: User, *, lock: bool = False) -> Module:
    module = db.get(Module, module_id, with_for_update=lock)
    if module is None or not is_course_author(db, module.course, current_user):
        raise HTTPException(status_code=404, detail="Module not found")
    return module


def _generate_without_retrieval(
    db: Session, doc: Document, body: GenerateRequest, current_user: User, full_access: bool,
):
    """Một job sinh bản đối chứng không RAG (nhóm llm_no_rag) của module RAG `paired_module_id`: cùng
    Learning Objective, cùng tài liệu, và theo mặc định cùng model và cờ tự kiểm đã sinh module RAG đó,
    để khác biệt giữa hai bản chỉ còn là RAG."""
    if body.use_retrieval:
        raise HTTPException(status_code=422, detail="paired_module_id chỉ dùng khi use_retrieval=false.")
    if body.paired_module_id is None:
        raise HTTPException(
            status_code=422,
            detail="Sinh không RAG cần paired_module_id: module RAG đi cặp để lấy Learning Objective.",
        )
    paired = _owned_module(db, body.paired_module_id, current_user)
    if paired.document_id != doc.id:
        raise HTTPException(status_code=422, detail="Module đi cặp không thuộc tài liệu này.")
    try:
        learning_objective_of(paired)
    except IncompleteModuleError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    if is_control(db, paired.id):
        raise HTTPException(status_code=422, detail="Module đi cặp phải là module sinh có RAG.")
    paired_payload = generation_payload_of(db, paired.id)
    alias = body.model_alias or paired_payload.get("model_alias")
    alias = _usable_alias(alias) if alias is not None else None
    self_check = body.self_check if "self_check" in body.model_fields_set else paired_payload.get("self_check", True)

    running = (
        db.query(Job.id)
        .filter(
            Job.job_type == JobType.module_generation, Job.document_id == doc.id,
            Job.status.in_([JobStatus.queued, JobStatus.running]),
        )
        .first()
    )
    if running is not None:
        raise HTTPException(status_code=409, detail="Tài liệu này đang tạo một mô-đun khác. Hãy chờ lượt đó xong.")

    reserve_generations(db, current_user, full_access=full_access)
    job = enqueue_job(
        db, job_type=JobType.module_generation, step="generate", document_id=doc.id,
        payload=control_payload(paired.id, alias, self_check, paired_payload.get("output_language", "vi"),
                                paired_payload.get("custom_instructions", "")),
    )
    db.commit()
    return {"job_id": job.id, "status": job.status}


@router.get("/concepts")
@limiter.limit("10/minute", key_func=user_or_address)
def list_concepts(
    request: Request, document_id: uuid.UUID, output_language: OutputLanguage = "vi",
    db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
):
    """The concepts the planner finds in the document, most important first, for the lecturer to pick
    the module's from. The first call for a document and language asks the planner, which can take
    longer than the proxy waits; the dialog then generates without a pick, as it did before."""
    doc = _owned_document(db, document_id, current_user)
    require_ready(doc)
    alias = current_user.default_model_alias
    try:
        with using_model(catalog.served_or_default(alias)):
            concepts = planner_concepts(db, doc, output_language)
    except Exception as exc:
        logger.warning(f"[concepts] document {doc.id}: the planner did not answer", exc_info=True)
        # Optional to the dialog, which still generates without a pick, so a provider error is not a 500.
        raise HTTPException(status_code=503, detail="Chưa lấy được danh sách khái niệm. Mô-đun sẽ tự chọn khái niệm quan trọng nhất.") from exc
    return [{"name": c.name, "summary": c.summary} for c in concepts]


@router.post("/generate")
@limiter.limit("10/minute", key_func=user_or_address)
def generate_module(
    request: Request, document_id: uuid.UUID, body: GenerateRequest | None = None,
    db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
):
    without_retrieval = body is not None and (not body.use_retrieval or body.paired_module_id is not None)
    # Network calls before the lock (Moodle, and the model probe), so the document row is not held
    # while they wait. The control arm reads its model from the paired module, so it probes later.
    full_access = has_full_access(db, current_user)
    alias = None if without_retrieval else _selected_alias(body, current_user)
    # FOR UPDATE: the "already generating" checks below read the jobs table, so
    # two requests for one document must not run them at the same moment or
    # both would pass and start the same work twice.
    doc = _owned_document(db, document_id, current_user, lock=True)
    require_ready(doc)

    if body is not None and without_retrieval:
        return _generate_without_retrieval(db, doc, body, current_user, full_access)

    self_check = body.self_check if body is not None else True

    output_language = body.output_language if body is not None else "vi"
    custom_instructions = body.custom_instructions if body is not None else ""
    # Bảng jobs giờ là nguồn sự thật DUY NHẤT cho "có đang sinh dở không" --
    # trước đây có 1 lock RIÊNG trong bộ nhớ (_generating_document_ids) cho
    # việc này; job queue tự nhiên thay thế nó, tránh 2 cơ chế song song có
    # thể lệch nhau. Chặn double-submit cùng document_id (double-click, đa
    # tab, hoặc UI mất state "đang sinh" sau khi remount page rồi bấm lại -
    # bug thật đã gặp và verify sống trong session này).
    existing = (
        db.query(Job)
        .filter(
            Job.job_type == JobType.module_generation, Job.document_id == document_id,
            Job.status.in_([JobStatus.queued, JobStatus.running]),
        )
        .first()
    )
    if existing is not None:
        raise HTTPException(
            status_code=409,
            detail="Tài liệu này đang tạo một mô-đun khác. Hãy chờ lượt đó xong.",
        )

    # generate_module() thật đo được mất 10+ phút (17 lệnh gọi LLM tuần tự) --
    # chạy nền qua job queue thay vì giữ request HTTP chờ suốt, xem
    # app/generation/module_generation_pipeline.py và app/jobs/queue.py.
    chosen = body.concept if body is not None else None
    concept = Concept(name=chosen.name, summary=chosen.summary, priority=1) if chosen is not None else None
    reserve_generations(db, current_user, full_access=full_access)
    job = enqueue_job(
        db, job_type=JobType.module_generation, step="generate", document_id=document_id,
        payload=generation_payload(alias, self_check, output_language, custom_instructions, concept),
    )
    db.commit()
    return {"job_id": job.id, "status": job.status}


@router.get("/jobs/{job_id}")
def get_module_job_status(
    job_id: uuid.UUID, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)
):
    job, _ = authored_document_job(db, job_id, current_user)
    return {
        "id": job.id, "step": job.step, "status": job.status,
        "attempts": job.attempts, "last_error": status_error(job),
        "module_id": job.module_id,
    }


@router.get("")
def list_modules(
    document_id: uuid.UUID, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)
):
    _owned_document(db, document_id, current_user)

    modules = (
        db.query(Module)
        .filter(Module.document_id == document_id)
        .order_by(Module.created_at.desc())
        .all()
    )
    return [
        {
            "id": m.id,
            "title": m.title,
            "learning_objective": m.learning_objective,
            "bloom_level": m.bloom_level,
            "component_count": len(m.components),
            "is_control": is_control(db, m.id),
        }
        for m in modules
    ]


_COMPONENT_ORDER = {
    ComponentType.content: 0,
    ComponentType.slides: 1,
    ComponentType.example: 2,
    ComponentType.quiz: 3,
    ComponentType.practice: 4,
    ComponentType.explanation: 5,
}


@router.get("/{module_id}")
def get_module(
    module_id: uuid.UUID, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)
):
    # Eager-loaded (self-audit found this was a real N+1: 1 module + 1
    # course + 1 components + 1-per-component questions query with the
    # default lazy='select' relationships -- 9 statements for a 6-component
    # module). joinedload for course (single row, needed only for the
    # ownership check); selectinload for the one-to-many chains, which
    # avoids the row-multiplication a joinedload would cause here.
    module = (
        db.query(Module)
        .options(
            joinedload(Module.course),
            selectinload(Module.components).selectinload(ModuleComponent.questions),
        )
        .filter(Module.id == module_id)
        .first()
    )
    if module is None or not is_course_author(db, module.course, current_user):
        raise HTTPException(status_code=404, detail="Module not found")
    # Components created in generate_module() all commit in one transaction, so
    # Postgres' now() (transaction time, not statement time) ties their
    # created_at — DB order is otherwise undefined. Sort by the fixed
    # pedagogical reading order instead (content -> slides -> ... -> explanation).
    ordered_components = sorted(module.components, key=lambda c: _COMPONENT_ORDER.get(c.type, 99))
    control = is_control(db, module.id)
    citations = None if control else resolved_citations(db, module)
    if citations is not None:
        citations = [
            c.model_copy(update={"locator": citation_label(module.document.filename, c.locator)})
            for c in citations
        ]
    return {
        "id": module.id,
        "title": module.title,
        "learning_objective": module.learning_objective,
        "bloom_level": module.bloom_level,
        "sub_objectives": module.sub_objectives,
        "generation_models": module.generation_models,
        "course_id": module.course_id,
        "moodle_course_id": module.course.moodle_course_id,
        "moodle_published_at": module.moodle_published_at,
        # Whether the last published Book is in the Moodle course linked now, to be updated in place.
        "moodle_updatable": module.moodle_cmid is not None and module.moodle_course_id == module.course.moodle_course_id,
        "is_control": control,
        "claim_citations": citations,
        "chat_edit_count": module_edit_count(db, module.id),
        # Why exports are blocked until the lecturer checks the content against its sources, if they are.
        "content_review": None if control else content_review_required(module),
        "components": [
            {
                "id": c.id,
                "type": c.type,
                "content": c.content,
                "version": c.version,
                "questions": [
                    {"id": q.id, "position": q.position, "stem": q.stem, "choices": q.choices,
                     "answer_key": q.answer_key, "explanation": q.explanation}
                    for q in c.questions
                ],
            }
            for c in ordered_components
        ],
    }


@router.patch("/{module_id}")
def update_module(
    module_id: uuid.UUID, title: str | None = Query(default=None, max_length=200, pattern=r"\S"), db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    module = _owned_module(db, module_id, current_user)
    if title is not None:
        module.title = title.strip()
    db.commit()
    return {"id": module.id, "title": module.title}


@router.delete("/{module_id}")
def delete_module(
    module_id: uuid.UUID, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)
):
    """Xóa một module đã sinh cùng bản đối chứng không RAG đi cặp với nó (nếu có).

    Components, câu hỏi, đánh giá, lịch sử chat-edit và job đã sinh module đều theo ON DELETE
    CASCADE. Bảng chỉ lưu thời điểm đẩy lên Moodle, không lưu id hoạt động, nên không có tham chiếu
    nào để dọn; Book/Quiz đã tạo trên Moodle giữ nguyên, giống như xóa khóa học.
    """
    module = _owned_module(db, module_id, current_user)
    # Cùng khóa với /modules/generate: một lượt sinh bản đối chứng không được chen vào giữa lúc kiểm và lúc xóa.
    _owned_document(db, module.document_id, current_user, lock=True)

    paired_jobs = db.query(Job).filter(
        Job.job_type == JobType.module_generation, Job.payload["paired_module_id"].astext == str(module.id)
    ).all()
    if any(j.status in (JobStatus.queued, JobStatus.running) for j in paired_jobs):
        raise HTTPException(
            status_code=409, detail="Bản đối chứng của mô-đun này đang được tạo. Hãy chờ xong rồi xóa."
        )
    control_ids = set(db.scalars(select(Module.id).where(Module.paired_module_id == module.id)))
    control_ids.update(db.scalars(select(Module.id).where(
        Module.generation_payload.is_(None),
        Module.id.in_([j.module_id for j in paired_jobs if j.module_id is not None]),
    )))
    check_study_references(db, {module.id, *control_ids})
    refuse_running_jobs(
        db, select(Job.status).where(Job.module_id == module.id, Job.job_type == JobType.review_generation),
        "Đang tạo bộ câu hỏi ôn tập. Hãy chờ xong rồi xóa mô-đun.",
    )
    # Bulk DELETE runs now, before the RAG module goes. Deleting both through the ORM in one flush
    # raced with the paired_module_id cascade, so the control row was sometimes already gone.
    if control_ids:
        db.execute(delete(Module).where(Module.id.in_(control_ids)))
    # Job đối chứng lỗi không có module để cascade, mà giữ lại thì nó mãi trỏ tới module không còn.
    for job in paired_jobs:
        if job.module_id is None:
            db.delete(job)
    db.delete(module)
    commit_deletion(db)
    return {"status": "deleted", "deleted_module_ids": [module_id, *sorted(control_ids)]}
