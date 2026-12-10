"""Record which failed quiz/practice questions hold the module back from export.

Questions saved before this revision only say passed/failed. The reasons saved with them are labelled
as in quiz_graph.QUESTION_CRITERIA, so a question blocks only when one of those reasons is a wrong or
unsupported answer, or a missing option. A failed question with no reason keeps blocking.

Revision ID: 0063_question_blocking
Revises: 0062_ingestion_consent_and_hash
"""

import json
import re

import sqlalchemy as sa

from alembic import op

revision = "0063_question_blocking"
down_revision = "0062_ingestion_consent_and_hash"
branch_labels = None
depends_on = None

# A label opens the reason string or follows "; ". "Explanation groundedness fail" does not match the first
# alternative, because the label must start right there.
_BLOCKING = re.compile(
    r"(?:^|; )(?:Groundedness fail:|Answerability fail:"
    r"|Syntax/IWF fail: (?:[^;]*; )*?(?:Key/phương án không hợp lệ|Phương án rỗng))"
)


def _blocking(question: dict) -> bool:
    if question.get("passed") is not False:
        return False
    reason = question.get("fail_reason")
    return not reason or bool(_BLOCKING.search(reason))


def _rewrite(change) -> None:
    conn = op.get_bind()
    rows = conn.execute(sa.text(
        "SELECT id, content FROM module_components WHERE type IN ('quiz', 'practice')"
    )).all()
    for component_id, content in rows:
        questions = content.get("questions") if isinstance(content, dict) else None
        if not isinstance(questions, list):
            continue
        updated = {**content, "questions": [change(q) if isinstance(q, dict) else q for q in questions]}
        conn.execute(sa.text("UPDATE module_components SET content = CAST(:content AS jsonb) WHERE id = :id"),
                     {"id": component_id, "content": json.dumps(updated, ensure_ascii=False)})


def upgrade():
    _rewrite(lambda q: {**q, "blocking": _blocking(q)})


def downgrade():
    _rewrite(lambda q: {k: v for k, v in q.items() if k != "blocking"})
