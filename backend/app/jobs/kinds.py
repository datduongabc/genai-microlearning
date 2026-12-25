"""What the queue needs to know about each job type: the step that runs it, and what fails along with it.

A new type is one entry in KINDS; app/jobs/queue.py claims, retries and gives up on every type the same way.
"""

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from importlib import import_module

from sqlalchemy.orm import Session

from app.jobs.failures import lecturer_message
from app.models import Document, DocumentStatus, FlashcardSet, Job, JobType, MediaStatus, ReviewSet, Video

logger = logging.getLogger(__name__)


def _fail_document(db: Session, job: Job) -> None:
    document = db.get(Document, job.document_id) if job.document_id is not None else None
    if document is not None:
        document.status = DocumentStatus.failed


def _payload_item(db: Session, job: Job, model: type, key: str):
    try:
        item_id = uuid.UUID(str((job.payload or {}).get(key)))
    except ValueError:
        logger.error(f"[job_queue] job {job.id} has no usable {key}")
        return None
    return db.get(model, item_id)


def _fail_flashcards(db: Session, job: Job) -> None:
    card_set = _payload_item(db, job, FlashcardSet, "flashcard_set_id")
    if card_set is not None:
        card_set.status = MediaStatus.failed


def _fail_review(db: Session, job: Job) -> None:
    review_set = _payload_item(db, job, ReviewSet, "review_set_id")
    if review_set is not None:
        review_set.status = MediaStatus.failed
        review_set.error = lecturer_message(job)


def _fail_video_script(db: Session, job: Job) -> None:
    video = _payload_item(db, job, Video, "video_id")
    if video is not None:
        video.status = MediaStatus.failed
        # The video page shows why, as the job's error is not on it; a system failure shows the
        # safe message, as the document list does, since an exception's text is no help there.
        video.error = lecturer_message(job)


def _fail_video_media(db: Session, job: Job) -> None:
    video = _payload_item(db, job, Video, "video_id")
    if video is not None:
        video.status = MediaStatus.failed
        # A run clears the error when it starts (app/video/illustrations.py, render.py), so one set
        # now is this run's own, naming each scene it could not draw or voice; lecturer_message
        # would cut it at 200 characters. A system failure may have come before that start, so it
        # shows its own. A failed render leaves video_key alone: learners keep the video they had.
        if job.system_failure or not video.error:
            video.error = lecturer_message(job)


@dataclass(frozen=True)
class JobKind:
    # "module:function", imported only when a job runs: the steps themselves import the queue.
    step: str
    # Marks what the job was making as failed. None: it makes nothing that waits in a "working" state.
    fail_target: Callable[[Session, Job], None] | None = None
    # Held mostly by the CPU of the task (ffmpeg and Chromium), not by waiting on a provider.
    renders: bool = False

    def run(self, job: Job) -> None:
        module, function = self.step.split(":")
        getattr(import_module(module), function)(job)


KINDS: dict[JobType, JobKind] = {
    JobType.document_pipeline: JobKind(
        "app.ingestion.document_pipeline:run_document_pipeline_step", _fail_document),
    # A module is only saved once it is complete, and a judge run keeps its results on the job:
    # their pages read the job's own status.
    JobType.module_generation: JobKind("app.generation.module_generation_pipeline:run_module_generation_step"),
    JobType.study_judge: JobKind("app.study.judge:run_study_judge_step"),
    JobType.flashcard_generation: JobKind("app.generation.flashcards:run_flashcard_step", _fail_flashcards),
    JobType.review_generation: JobKind("app.generation.review_questions:run_review_step", _fail_review),
    JobType.video_script: JobKind("app.generation.video_script:run_video_script_step", _fail_video_script),
    JobType.video_images: JobKind("app.video.illustrations:run_video_images_step", _fail_video_media),
    JobType.video_render: JobKind("app.video.render:run_video_render_step", _fail_video_media, renders=True),
}

RENDER_JOB_TYPES = tuple(job_type for job_type, kind in KINDS.items() if kind.renders)
