"""The files a module is downloaded as."""

import uuid
from io import BytesIO
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pptx import Presentation
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.api.modules import _owned_module
from app.db import get_db
from app.export import scorm
from app.export.lesson import build_book_chapters, content_review_required, failing_questions
from app.generation.module_generation_pipeline import generation_payload_of, is_control
from app.models import ComponentType, User

router = APIRouter(prefix="/modules", tags=["modules"], dependencies=[Depends(get_current_user)])


@router.get("/{module_id}/slides.pptx")
def export_slides(
    module_id: uuid.UUID, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)
):
    module = _owned_module(db, module_id, current_user)
    if review := content_review_required(module):
        raise HTTPException(status_code=422, detail=review)
    component = next((c for c in module.components if c.type == ComponentType.slides), None)
    if component is None:
        raise HTTPException(status_code=404, detail="Slides not found")
    deck = Presentation()
    for entry in component.content["slides"]:
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = entry["title"]
        frame = slide.placeholders[1].text_frame
        for index, bullet in enumerate(b for b in entry["bullets"] if b):
            paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
            paragraph.text = bullet
    output = BytesIO()
    deck.save(output)
    return Response(
        content=output.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(module.title + '.pptx', safe='')}"},
    )


@router.get("/{module_id}/scorm.zip")
def export_scorm(
    module_id: uuid.UUID, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)
):
    """Download the module as a SCORM 1.2 ZIP."""
    module = _owned_module(db, module_id, current_user)
    if is_control(db, module.id):
        raise HTTPException(status_code=422, detail="Bản đối chứng chỉ dùng cho nghiên cứu nên không xuất ra ngoài được.")
    if review := content_review_required(module):
        raise HTTPException(status_code=422, detail=review)
    failing = failing_questions(module)
    if failing:
        raise HTTPException(
            status_code=422,
            detail=f"Còn {len(failing)} câu hỏi cần xem lại ({', '.join(failing)}). "
            "Lý do ghi dưới từng câu; hãy sửa trước khi xuất gói SCORM.",
        )
    if not build_book_chapters(module):
        raise HTTPException(status_code=422, detail="Mô-đun chưa có nội dung nào để xuất.")
    return Response(
        content=scorm.build_package(module, output_language=generation_payload_of(db, module.id)["output_language"]),
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(module.title + ' - SCORM.zip', safe='')}"},
    )
