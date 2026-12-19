import uuid
from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, SmallInteger, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.models import created_at_column, uuid_pk


class PublishedQuestion(Base):
    __tablename__ = "published_questions"
    __table_args__ = (
        CheckConstraint("component IN ('quiz', 'practice')", name="published_questions_component_check"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    course_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"), index=True)
    module_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("modules.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(Text, unique=True)
    component: Mapped[str] = mapped_column(Text)
    position: Mapped[int]
    target: Mapped[str | None] = mapped_column(Text)
    stem: Mapped[str] = mapped_column(Text)
    choices: Mapped[list[str]] = mapped_column(JSONB)
    correct_index: Mapped[int]
    created_at: Mapped[datetime] = created_at_column()


class QuizAnswer(Base):
    __tablename__ = "quiz_answers"

    published_question_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("published_questions.id", ondelete="CASCADE"), primary_key=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    attempt_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    attempt_number: Mapped[int]
    correct: Mapped[bool]
    choice: Mapped[int | None] = mapped_column(SmallInteger)
    answered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ReviewAnswer(Base):
    __tablename__ = "review_answers"
    __table_args__ = (CheckConstraint("choice BETWEEN 0 AND 3", name="review_answers_choice_check"),)

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    question_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    review_set_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("review_sets.id", ondelete="CASCADE"), index=True)
    target: Mapped[str] = mapped_column(Text)
    choice: Mapped[int] = mapped_column(SmallInteger)
    correct: Mapped[bool]
    answered_at: Mapped[datetime] = created_at_column()


class QuizResultCursor(Base):
    __tablename__ = "quiz_result_cursors"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    moodle_user_id: Mapped[int]
    after_time: Mapped[int] = mapped_column(BigInteger, server_default="0")
    after_id: Mapped[int] = mapped_column(BigInteger, server_default="0")
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
