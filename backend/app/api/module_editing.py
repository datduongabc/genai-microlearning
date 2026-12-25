"""A module changed by its lecturer: by hand, by asking in words, and checked against its sources."""

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session

from app.api.chat import ChatRequest, LatestChatResponse, _get_or_create_session, _latest_session, _response
from app.api.deps import get_current_user
from app.api.modules import _owned_module
from app.auth.rate_limit import limiter, user_or_address
from app.chat.service import HISTORY_TURNS, QuizQuestionEdit, module_edit_count, propose_module_edit
from app.config import settings
from app.db import get_db, release_connection
from app.export.lesson import find_component
from app.generation import module_review
from app.generation.content import ContentOutput, resolve_citations
from app.generation.example import ExampleOutput
from app.generation.inline_citations import citation_content, has_markers
from app.generation.limits import reserve_edit, reserve_evidence_check
from app.generation.module_generation_pipeline import concept_query_of, generation_payload_of, is_control
from app.generation.slides import SlidesOutput
from app.generation.study_packets import reference_scope_chunks, reference_size, resolved_citations, small_reference
from app.llm import catalog
from app.llm.gateway import using_model
from app.models import ChatMessage, ChatRole, ChatSession, ComponentType, Module, ModuleComponent, Question, User
from app.retrieval.search import ChunkScope, retrieve

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/modules", tags=["modules"], dependencies=[Depends(get_current_user)])


def _ai_original(component: ModuleComponent) -> dict:
    if "ai_original" in component.content:
        return component.content["ai_original"]
    if component.type not in (ComponentType.quiz, ComponentType.practice):
        return component.content
    return {
        "content": component.content,
        "questions": [{
            "id": str(q.id), "position": q.position, "stem": q.stem, "choices": q.choices,
            "answer_key": q.answer_key, "explanation": q.explanation,
        } for q in component.questions],
    }


class ComponentUpdate(BaseModel):
    content: dict
    # The component's version the edit was made from.
    version: int


# The shape a manual edit must keep, as the Book, the SCORM package and the editors read it. Not the generation's
# counts (two examples, two to eight slides): a lecturer may keep fewer.
class _SlideEdit(BaseModel):
    model_config = ConfigDict(extra="allow")
    title: str
    bullets: list[str]


class _SlidesEdit(BaseModel):
    model_config = ConfigDict(extra="allow")
    slides: list[_SlideEdit] = Field(min_length=1)


class _ExampleEdit(BaseModel):
    model_config = ConfigDict(extra="allow")
    context: str
    analysis: str


class _ExamplesEdit(BaseModel):
    model_config = ConfigDict(extra="allow")
    examples: list[_ExampleEdit] = Field(min_length=1)


class _ExplanationItemEdit(BaseModel):
    model_config = ConfigDict(extra="allow")
    component: Literal["quiz", "practice"]
    position: int = Field(ge=0)
    reasoning: str | None = None
    explanation_text: str


class _ExplanationsEdit(BaseModel):
    model_config = ConfigDict(extra="allow")
    items: list[_ExplanationItemEdit]


_EDIT_SHAPES = {ComponentType.slides: _SlidesEdit, ComponentType.example: _ExamplesEdit,
                ComponentType.explanation: _ExplanationsEdit}
STALE_EDIT = "Phần này vừa được sửa ở nơi khác. Hãy tải lại trang rồi sửa tiếp."


def _check_version(component: ModuleComponent, version: int) -> None:
    if component.version != version:
        raise HTTPException(status_code=409, detail=STALE_EDIT)


@router.patch("/{module_id}/components/{component_id}")
def update_component(
    module_id: uuid.UUID, component_id: uuid.UUID, payload: ComponentUpdate, db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _owned_module(db, module_id, current_user)
    component = db.get(ModuleComponent, component_id, with_for_update=True)
    if component is None or component.module_id != module_id:
        raise HTTPException(status_code=404, detail="Component not found")
    _check_version(component, payload.version)
    content = {k: v for k, v in payload.content.items() if k != "ai_original"}
    if component.type in (ComponentType.quiz, ComponentType.practice):
        # Their questions are rows, edited one by one; this would only replace the generation's checks.
        raise HTTPException(status_code=422, detail="Câu hỏi được sửa từng câu.")
    if component.type in _EDIT_SHAPES:
        try:
            content.update(_EDIT_SHAPES[component.type].model_validate(content).model_dump())
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail="Nội dung không đúng dạng nên chưa được lưu.") from exc
    if component.type == ComponentType.content:
        markdown = content.get("markdown")
        if not isinstance(markdown, str):
            raise HTTPException(status_code=422, detail="Content Markdown is required")
        for key in ("groundedness_reviewed", "source_map", "inline_citations", "claim_citations", "source_locators"):
            content.pop(key, None)
        if "source_map" in component.content:
            try:
                # The client may send metadata copied before an edit, but cannot replace the source map.
                content.update(citation_content(markdown, component.content["source_map"]))
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        else:
            if has_markers(markdown):
                raise HTTPException(status_code=422, detail="Content without a source map must not contain citations")
            # Keep legacy display on unchanged text; changed text cannot retain copied old claims.
            unchanged = markdown == component.content.get("markdown")
            content["claim_citations"] = component.content.get("claim_citations", []) if unchanged else []
            content["source_locators"] = component.content.get("source_locators", []) if unchanged else []
    content["ai_original"] = _ai_original(component)
    if component.type == ComponentType.content:
        original = content["ai_original"].get("markdown", "")
        previously_reviewed = component.content.get("groundedness_reviewed") is True
        changed = markdown.strip() != (component.content.get("markdown") or "").strip()
        if markdown.strip() and markdown.strip() != (original or "").strip() and (changed or previously_reviewed):
            content["groundedness_reviewed"] = True
    component.content = content
    component.version += 1
    db.commit()
    return {"id": component.id, "content": component.content, "version": component.version}


class ContentReview(BaseModel):
    # The content's version the lecturer checked.
    version: int


@router.post("/{module_id}/content-review")
def confirm_content_review(
    module_id: uuid.UUID, payload: ContentReview, db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The lecturer checked the content against its sources and keeps it as it is, which unblocks its exports."""
    module = _owned_module(db, module_id, current_user)
    if is_control(db, module.id):
        raise HTTPException(status_code=422, detail="Bản đối chứng không dùng tài liệu.")
    content = next((c for c in module.components if c.type == ComponentType.content), None)
    if content is None:
        raise HTTPException(status_code=404, detail="Component not found")
    component = db.get(ModuleComponent, content.id, with_for_update=True)
    # Confirms the text the lecturer read, not one an edit has since replaced.
    _check_version(component, payload.version)
    component.content = {**component.content, "groundedness_reviewed": True}
    component.version += 1
    db.commit()
    return {"id": component.id, "content": component.content, "version": component.version}


class QuestionUpdate(BaseModel):
    stem: str = Field(min_length=1)
    choices: list[str] = Field(min_length=2)
    answer_key: int = Field(ge=0)
    explanation: str
    # The version of the question's quiz or practice the edit was made from.
    version: int


@router.patch("/{module_id}/questions/{question_id}")
def update_question(
    module_id: uuid.UUID, question_id: uuid.UUID, payload: QuestionUpdate, db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    module = _owned_module(db, module_id, current_user)
    question = db.get(Question, question_id)
    if question is None:
        raise HTTPException(status_code=404, detail="Question not found")
    component = db.get(ModuleComponent, question.component_id, with_for_update=True)
    if component.module_id != module_id or component.type not in (ComponentType.quiz, ComponentType.practice):
        raise HTTPException(status_code=404, detail="Question not found")
    _check_version(component, payload.version)
    _apply_question_update(_lock_explanation(db, module), component, question, payload)
    db.commit()
    return {"id": question.id, "stem": question.stem, "choices": question.choices,
            "answer_key": question.answer_key, "explanation": question.explanation, "version": component.version}


def _lock_explanation(db: Session, module: Module) -> ModuleComponent | None:
    explanation = find_component(module, ComponentType.explanation)
    if explanation is not None:
        # Practice and Quiz both replace this JSON. Read the other editor's changes under the lock.
        db.refresh(explanation, with_for_update=True)
    return explanation


def _apply_question_update(explanation: ModuleComponent | None, component: ModuleComponent, question: Question,
                           payload: QuestionUpdate) -> None:
    if payload.answer_key >= len(payload.choices) or not payload.stem.strip() or any(not c.strip() for c in payload.choices):
        raise HTTPException(status_code=422, detail="Câu hỏi, phương án và đáp án không hợp lệ.")
    if len({c.strip() for c in payload.choices}) < len(payload.choices):
        raise HTTPException(status_code=422, detail="Các phương án phải khác nhau.")
    items = explanation.content.get("items", []) if explanation is not None else []
    # Keep the whole untouched component once; the publisher reads only the live question rows.
    component.content = {**component.content, "ai_original": _ai_original(component), "questions": [
        {**q, "passed": True, "blocking": False, "fail_reason": None} if i == question.position else q
        for i, q in enumerate(component.content.get("questions", []))
    ]}
    question.stem = payload.stem
    question.choices = {"options": payload.choices}
    question.answer_key = str(payload.answer_key)
    question.explanation = payload.explanation
    component.version += 1
    if explanation is not None:
        explanation.version += 1
        explanation.content = {**explanation.content,
            "ai_original": explanation.content.get("ai_original", explanation.content), "items": [
            {**item, "explanation_text": payload.explanation}
            if item.get("component") == component.type.value and item.get("position") == question.position
            else item for item in items
        ]}


@router.post("/{module_id}/review")
@limiter.limit("3/minute", key_func=user_or_address)
def review_module(
    request: Request, module_id: uuid.UUID, versions: dict[uuid.UUID, int],
    db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
):
    module = _owned_module(db, module_id, current_user)
    if is_control(db, module.id):
        raise HTTPException(status_code=422, detail="Bản đối chứng không dùng tài liệu.")
    if versions != {c.id: c.version for c in module.components}:
        raise HTTPException(status_code=409, detail=STALE_EDIT)
    targets = module_review.current_targets(module)
    if not targets:
        raise HTTPException(status_code=422, detail="Chưa có nội dung để kiểm tra.")
    count, characters = reference_size(db, module)
    if not count:
        raise HTTPException(status_code=422, detail="Chưa có đoạn nguồn để đối chiếu.")
    reserve_evidence_check(db, current_user)
    complete = small_reference(count, characters)
    if complete:
        chunks = reference_scope_chunks(db, module)
    else:
        chunks = retrieve(db, module.course_id, concept_query_of(module), top_k=12,
                          scope=ChunkScope(module.document_id), wait=False)
    if not chunks:
        raise HTTPException(status_code=422, detail="Chưa có đoạn nguồn để đối chiếu.")
    generator = generation_payload_of(db, module.id).get("model_alias") or settings.llm_model
    filename = module.document.filename
    release_connection(db)
    try:
        items = module_review.check(targets, chunks, filename, generator)
    except Exception:
        logger.exception("Module evidence check failed for %s", module_id)
        raise HTTPException(status_code=502, detail="Chưa kiểm tra được học liệu. Vui lòng thử lại.") from None
    return {"items": items, "complete": complete, "source_count": len(chunks)}


@router.post("/{module_id}/chat-edit")
@limiter.limit("20/minute", key_func=user_or_address)
def chat_edit_module(
    request: Request, module_id: uuid.UUID, payload: ChatRequest,
    db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
):
    module = _owned_module(db, module_id, current_user)
    if is_control(db, module.id):
        raise HTTPException(
            status_code=422,
            detail="Bản đối chứng chỉ dùng cho nghiên cứu nên không sửa theo yêu cầu được.",
        )
    message = payload.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="message is required")
    reserve_edit(db, current_user)
    history = []
    if payload.session_id is not None:
        session = _get_or_create_session(db, module.course_id, payload.session_id, message, current_user.id, module.id)
        history_rows = db.query(ChatMessage).filter(ChatMessage.session_id == session.id).order_by(
            ChatMessage.created_at.desc(), ChatMessage.id.desc(),
        ).limit(HISTORY_TURNS).all()
        history = [{"role": r.role.value, "content": r.content} for r in reversed(history_rows)]
    count, characters = reference_size(db, module)
    chunks = []
    if small_reference(count, characters):
        chunks = reference_scope_chunks(db, module)
    elif count:
        chunks = retrieve(db, module.course_id, message, top_k=8, scope=ChunkScope(module.document_id), wait=False)
    # The passages the content already cites stay citable: the model sees them under IDs too.
    citations = resolved_citations(db, module) or []
    cited = {c.chunk_id for c in citations if c.chunk_id} - {str(c.id) for c in chunks}
    if cited:
        chunks = [*chunks, *reference_scope_chunks(db, module, cited)]
    generation = generation_payload_of(db, module.id)
    # Load the prompt before releasing the connection and remember which rows its numbers refer to.
    component_ids = {c.type.value: c.id for c in module.components}
    question_ids = {(c.id, q.position + 1): q.id for c in module.components for q in c.questions}
    release_connection(db)
    try:
        with using_model(catalog.served_or_default(generation.get("model_alias"))):
            edit = propose_module_edit(
                message, module, chunks, history, generation.get("output_language", "vi"), citations)
        # Even a clarification writes history. Access or the session may have disappeared meanwhile.
        db.expire_all()
        module = _owned_module(db, module_id, current_user, lock=True)
        if payload.session_id is not None:
            session = db.get(ChatSession, payload.session_id, with_for_update=True)
            if (session is None or session.course_id != module.course_id or session.module_id != module_id
                    or session.user_id != current_user.id):
                raise HTTPException(status_code=404, detail="Chat session not found")
        applied = edit.target is not None
        if not applied:
            if edit.revised is not None or edit.question_number is not None:
                raise ValueError("Clarification must not contain an edit")
        else:
            component_id = component_ids.get(edit.target)
            if component_id is None or edit.revised is None:
                raise ValueError("Missing component or revision")
            component = db.get(ModuleComponent, component_id, with_for_update=True)
            if component is None or component.module_id != module_id or component.type.value != edit.target:
                raise HTTPException(status_code=404, detail="Component not found")
            schemas = {"content": ContentOutput, "slides": SlidesOutput, "example": ExampleOutput,
                       "quiz": QuizQuestionEdit, "practice": QuizQuestionEdit}
            revised = schemas[edit.target].model_validate(edit.revised.model_dump())
            if edit.target in ("quiz", "practice"):
                question_id = question_ids.get((component_id, edit.question_number))
                if question_id is None:
                    raise ValueError("Question position not found")
                question = db.get(Question, question_id, with_for_update=True)
                if (question is None or question.component_id != component_id
                        or question.position + 1 != edit.question_number):
                    raise HTTPException(status_code=404, detail="Question not found")
                _apply_question_update(_lock_explanation(db, module), component, question, QuestionUpdate(
                    stem=revised.stem, choices=revised.choices, answer_key=revised.correct_index,
                    # Read again under the lock just above, so the model's edit is never stale.
                    explanation=revised.explanation, version=component.version,
                ))
            else:
                if edit.question_number is not None:
                    raise ValueError("Question number only applies to quiz/practice")
                content = revised.model_dump()
                if edit.target == "content":
                    sourced = resolve_citations(revised, chunks)
                    content = sourced.model_dump()
                    content["markdown"] = content.pop("content")
                prior = {k: v for k, v in component.content.items() if edit.target != "content" or k != "claim_citations"}
                if edit.target == "content" and content["markdown"] != prior.get("markdown"):
                    prior.pop("groundedness_reviewed", None)
                component.content = {**prior, **content,
                                     "ai_original": component.content.get("ai_original", component.content)}
                component.version += 1
    except (ValidationError, ValueError) as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail="Kết quả chỉnh sửa không hợp lệ nên mô-đun chưa thay đổi. Hãy thử lại.") from exc
    if payload.session_id is None:
        session = _get_or_create_session(db, module.course_id, None, message, current_user.id, module.id)
    now = datetime.now(UTC)
    db.add_all([
        ChatMessage(session_id=session.id, role=ChatRole.user, content=message, citations=[],
                    created_at=now),
        ChatMessage(session_id=session.id, role=ChatRole.assistant, content=edit.reply,
                    citations=[], applied_edit=applied, created_at=now + timedelta(microseconds=1)),
    ])
    db.commit()
    return {"session_id": session.id, "reply": edit.reply, "applied": applied,
            "edit_count": module_edit_count(db, module.id)}


@router.get("/{module_id}/chat-edit/latest", response_model=LatestChatResponse)
def get_latest_module_chat(
    module_id: uuid.UUID, db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
):
    module = _owned_module(db, module_id, current_user)
    session = _latest_session(db, module.course_id, current_user.id, module.id)
    if session is None:
        return LatestChatResponse(session_id=None, messages=[])
    return LatestChatResponse(session_id=session.id, messages=[_response(m) for m in session.messages])


@router.post("/{module_id}/chat-edit/sessions", status_code=201)
@limiter.limit("30/minute", key_func=user_or_address)
def start_new_module_chat(
    request: Request, module_id: uuid.UUID, db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    module = _owned_module(db, module_id, current_user)
    if is_control(db, module.id):
        raise HTTPException(
            status_code=422,
            detail="Bản đối chứng chỉ dùng cho nghiên cứu nên không sửa theo yêu cầu được.",
        )
    latest = _latest_session(db, module.course_id, current_user.id, module.id)
    if latest is not None and not latest.messages:
        return {"session_id": latest.id}
    session = ChatSession(course_id=module.course_id, user_id=current_user.id, module_id=module.id, title=None)
    db.add(session)
    db.commit()
    return {"session_id": session.id}
