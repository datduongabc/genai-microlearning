"""Cặp gói nghiên cứu cho một module RAG: gói của chính module đó (nhóm rag_llm) và gói của module do
chính pipeline đó sinh với `use_retrieval=False` trên cùng Learning Objective (nhóm llm_no_rag).

Hai gói cùng chủ đề, cùng Learning Objective và cùng một bộ tài liệu đối chiếu cho người và mô hình
chấm; quy tắc phạm vi và độ phủ ở docs/rubric.md, mục 7. Không lấy riêng các đoạn module RAG
đã trích dẫn: như vậy bản RAG được chấm trên những gì nó tự chọn, và được lợi.

Gói chỉ chứa nội dung, không chứa gì lộ nhóm hay nguồn (tên tệp, tên môn, tên model); mã ẩn danh do
phân hệ nghiên cứu gán khi nạp gói. Nhóm, mã cặp và model đã sinh nằm ở tệp nghiên cứu bọc ngoài gói
(StudyFile), dành cho người nghiên cứu và bước chấm, không bao giờ đưa cho người hay mô hình chấm.
"""

import uuid
from collections import defaultdict
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, load_only

from app.generation.claim_evaluation import ReferenceEvidence, StoredCitation
from app.generation.evaluation import (
    ExampleInput,
    ModuleContentInput,
    QuizQuestionInput,
    SlideInput,
)
from app.generation.inline_citations import derive_citations, replace_markers
from app.generation.module_generation_pipeline import (
    IncompleteModuleError,
    concept_query_of,
    control_payload,
    generation_payload_of,
    is_control,
    learning_objective_of,
    matching_control,
    run_module_generation,
)
from app.generation.quiz_references import quiz_text_for_readers
from app.llm.gateway import experiment_mode, using_model
from app.models import Chunk, ComponentType, Job, JobStatus, JobType, Module
from app.retrieval.search import ChunkScope, retrieve

# Cùng số đoạn tối thiểu mà pipeline RAG lấy khi đặt Learning Objective.
REFERENCE_MIN_K = 8
REFERENCE_MAX_CHUNKS = 64
REFERENCE_MAX_CHARACTERS = 120_000


class StudyFile(BaseModel):
    """Một tệp của thư mục nghiên cứu: gói đem chấm cùng những gì chỉ người nghiên cứu được biết.
    `generator_model` giữ alias yêu cầu; `generation_models` ghi model thực sự phục vụ từng lượt."""

    pair_id: str
    group: Literal["rag_llm", "llm_no_rag"]
    generator_model: str
    # Successful served models, outside the blinded packet. Empty for legacy exports.
    generation_models: list[dict[str, str]] = []
    packet: ModuleContentInput
    reference: ReferenceEvidence = ReferenceEvidence()
    claim_citations: list[StoredCitation] | None = None


def reference_chunks(db: Session, module: Module) -> list[str]:
    if small_reference(*reference_size(db, module)):
        return [c.content for c in reference_scope_chunks(db, module)]
    scope = ChunkScope(module.document_id)
    chunks = retrieve(db, module.course_id, concept_query_of(module), top_k=None, min_k=REFERENCE_MIN_K, scope=scope)
    return [c.content for c in chunks]


def reference_scope_chunks(db: Session, module: Module, chunk_ids: set[str] | None = None) -> list[Chunk]:
    """The document's passages in reading order, or only `chunk_ids` among them, without their vectors."""
    query = db.query(Chunk).options(load_only(
        Chunk.id, Chunk.document_id, Chunk.chunk_index, Chunk.content, Chunk.source_ref,
    )).filter(Chunk.document_id == module.document_id, Chunk.course_id == module.course_id)
    if chunk_ids is not None:
        query = query.filter(Chunk.id.in_([uuid.UUID(chunk_id) for chunk_id in chunk_ids]))
    return query.order_by(Chunk.chunk_index).all()


def reference_size(db: Session, module: Module) -> tuple[int, int]:
    """How many passages the module's document has and their characters, counted without reading them."""
    count, characters = db.query(func.count(Chunk.id), func.coalesce(func.sum(func.length(Chunk.content)), 0)).filter(
        Chunk.document_id == module.document_id, Chunk.course_id == module.course_id,
    ).one()
    return count, characters


def small_reference(count: int, characters: int) -> bool:
    return 0 < count <= REFERENCE_MAX_CHUNKS and characters <= REFERENCE_MAX_CHARACTERS


def study_evidence(db: Session, module: Module, sources: list[str]) -> tuple[ReferenceEvidence, list[StoredCitation] | None]:
    """Snapshot reference coverage and resolve saved locators within this document only.

    Repeated locators are ambiguous: never choose an arbitrary chunk or a supporting neighbour.
    Legacy Content without claim_citations stays missing, distinct from a recorded empty list.
    """
    chunks = reference_scope_chunks(db, module) if small_reference(*reference_size(db, module)) else []
    complete = bool(chunks) and sources == [c.content for c in chunks]
    reference = ReferenceEvidence(
        coverage="complete" if complete else "unknown",
        chunk_ids=[str(c.id) for c in chunks] if complete else [],
        total_chunks=len(chunks) if complete else None,
    )
    return reference, resolved_citations(db, module, use_ai_original=True)


def resolved_citations(
    db: Session, module: Module, *, use_ai_original: bool = False,
) -> list[StoredCitation] | None:
    """Resolve saved Content citations within the module's document, without guessing ties.

    A citation saved with a `chunk_id` points at exactly that chunk, so it is found or missing.
    Modules saved before citations carried one hold only the locator the model copied, which is
    matched against the chunks' locators and is ambiguous when several share it."""
    content = _component(module, ComponentType.content)
    original = (_original_content(content) if use_ai_original else content.content) if content else {}
    saved = original.get("claim_citations")
    if "source_map" in original:
        saved = [c.model_dump() for c in derive_citations(
            original.get("markdown") or "", original["source_map"])]
    if saved is None:
        return None
    chunk_ids = set()
    locators = set()
    for item in saved:
        if "chunk_id" not in item:
            if item["locator"]:
                locators.add(item["locator"])
        elif isinstance(item["chunk_id"], str):
            try:
                chunk_ids.add(uuid.UUID(item["chunk_id"]))
            except ValueError:
                continue  # A malformed stored ID is still a missing citation.

    by_id = {}
    by_locator = defaultdict(list)
    if chunk_ids or locators:
        candidates = db.query(Chunk.id, Chunk.source_ref, Chunk.content).filter(
            Chunk.document_id == module.document_id, Chunk.course_id == module.course_id,
            or_(Chunk.id.in_(chunk_ids), Chunk.source_ref.in_(locators)),
        ).all()
        by_id = {str(c.id): c for c in candidates}
        for chunk in candidates:
            if chunk.source_ref in locators:
                by_locator[chunk.source_ref].append(chunk)

    citations = []
    for item in saved:
        if "chunk_id" in item:
            matches = [by_id[item["chunk_id"]]] if item["chunk_id"] in by_id else []
        else:
            matches = by_locator.get(item["locator"], [])
        chunk = matches[0] if len(matches) == 1 else None
        citations.append(StoredCitation(
            claim=item["claim"], locator=item["locator"],
            **{k: item[k] for k in ("source_id", "start", "end", "marker_start", "marker_end") if k in item},
            chunk_id=str(chunk.id) if chunk else None, chunk_content=chunk.content if chunk else None,
            resolution="resolved" if chunk else "ambiguous" if matches else "missing",
        ))
    return citations


def _component(module: Module, component_type: ComponentType):
    return next((c for c in module.components if c.type == component_type), None)


def _original_content(component) -> dict:
    return component.content.get("ai_original", component.content)


def _saved_content(component) -> dict:
    return component.content


def _questions(module: Module, component_type: ComponentType, reviewed: bool = False) -> list[QuizQuestionInput]:
    content_of = _saved_content if reviewed else _original_content
    component = _component(module, component_type)
    explanation = _component(module, ComponentType.explanation)
    edited = {
        int(item["position"]): item.get("explanation_text") or ""
        for item in ((content_of(explanation).get("items") or []) if explanation else [])
        if item.get("component") == component_type.value
    }
    original = component.content.get("ai_original", {}) if component else {}
    # The question rows always hold the current text; the first draft is kept only once one is edited.
    if not reviewed and "content" in original and "questions" in original:
        return [QuizQuestionInput(
            stem=q["stem"], choices=list(q["choices"].get("options", [])),
            correct_index=int(q["answer_key"]),
            explanation=q.get("explanation") or "",
        ) for q in original["questions"]]
    return [
        QuizQuestionInput(
            stem=q.stem, choices=list(q.choices.get("options", [])), correct_index=int(q.answer_key),
            explanation=edited.get(q.position) or q.explanation or "",
        )
        for q in (component.questions if component else [])
    ]


def blind_module_packet(packet: ModuleContentInput) -> ModuleContentInput:
    """Clean the learner-visible question fields without changing the evidence or the answer keys."""
    def blind(question: QuizQuestionInput) -> QuizQuestionInput:
        stem, choices, explanation = quiz_text_for_readers(question.stem, question.choices, question.explanation)
        return question.model_copy(update={"stem": stem, "choices": choices, "explanation": explanation})

    return packet.model_copy(update={
        # Blanking markers keeps offsets used by the claim evaluation outputs.
        "content_markdown": replace_markers(packet.content_markdown, lambda m: " " * len(m[0])),
        "quiz": [blind(q) for q in packet.quiz],
        "practice": blind(packet.practice),
    })


def module_packet(module: Module, sources: list[str], reviewed: bool = False) -> ModuleContentInput:
    """Gói của một module đã lưu, như nhau cho cả hai nhóm. `reviewed` lấy bản giảng viên đã sửa thay cho
    bản AI sinh ban đầu."""
    content_of = _saved_content if reviewed else _original_content
    quiz = _questions(module, ComponentType.quiz, reviewed)
    practice = _questions(module, ComponentType.practice, reviewed)
    if not quiz or not practice:
        raise IncompleteModuleError("Module chưa có câu quiz hoặc câu practice nào, chưa đưa vào nghiên cứu được.")
    content = _component(module, ComponentType.content)
    slides = _component(module, ComponentType.slides)
    examples = _component(module, ComponentType.example)
    return blind_module_packet(ModuleContentInput(
        anon_id="",
        topic=module.title,
        bloom_level=module.bloom_level,
        learning_objective=module.learning_objective,
        sub_objectives=list(module.sub_objectives or []),
        content_markdown=(content_of(content).get("markdown") or "") if content else "",
        slides=[SlideInput(**s) for s in ((content_of(slides).get("slides") or []) if slides else [])],
        examples=[ExampleInput(**e) for e in ((content_of(examples).get("examples") or []) if examples else [])],
        quiz=quiz,
        practice=practice[0],
        source_chunks=sources,
    ))


def _control_of(db: Session, module: Module, model_alias: str | None, self_check: bool) -> Module:
    """Dùng lại bản đối chứng khớp điều kiện lưu trên module, dự phòng bằng job cho module cũ;
    nếu chưa có thì sinh mới và ghi job đã xong như nhánh đối chứng qua API."""
    paired_payload = generation_payload_of(db, module.id)
    model_alias = model_alias or paired_payload.get("model_alias")
    output_language = paired_payload.get("output_language", "vi")
    custom_instructions = paired_payload.get("custom_instructions", "")
    payload = control_payload(module.id, model_alias, self_check, output_language, custom_instructions)
    existing = matching_control(db, module.id, payload)
    if existing is not None:
        return existing
    with experiment_mode(), using_model(model_alias):
        control = run_module_generation(
            db, module.document, self_check=self_check, use_retrieval=False, paired_module=module,
            output_language=output_language, custom_instructions=custom_instructions,
        )
    db.add(Job(
        job_type=JobType.module_generation, step="generate", status=JobStatus.done, document_id=control.document_id,
        module_id=control.id, payload=payload,
    ))
    db.commit()
    return control


def study_pair(
    db: Session, module: Module, model_alias: str | None, self_check: bool = True,
    generation_models: dict | None = None,
) -> tuple[ModuleContentInput, ModuleContentInput]:
    """(gói rag_llm, gói llm_no_rag). Bản đối chứng là một module sinh bằng chính pipeline RAG với
    `use_retrieval=False`, lưu như mọi module khác và dùng lại ở các lần xuất sau. `model_alias` là
    alias yêu cầu của module RAG. Điều kiện so sánh model sinh nằm trong docs/gateway-routing.md.
    `self_check` phải là cờ đã dùng khi sinh module RAG để không lẫn khác biệt giữa hai chế độ."""
    if is_control(db, module.id):
        raise ValueError(f"Module {module.id} là bản đối chứng không RAG, không phải module RAG.")
    learning_objective_of(module)
    sources = reference_chunks(db, module)
    rag = module_packet(module, sources)
    control = _control_of(db, module, model_alias, self_check)
    if generation_models is not None:
        generation_models.update(rag_llm=module.generation_models or [], llm_no_rag=control.generation_models or [])
    return rag, module_packet(control, sources)
