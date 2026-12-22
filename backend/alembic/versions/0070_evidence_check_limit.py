"""Evidence checks of a module are counted a day per account, as changes asked for in words are.

Each one is a paid model call, and only a per-minute rate limit held them before.
"""
import sqlalchemy as sa

from alembic import op

revision = "0070_evidence_check_limit"
down_revision = "0069_upload_course_lock"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("evidence_check_day", sa.Date(), nullable=True))
    op.add_column("users", sa.Column("evidence_check_count", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("users", "evidence_check_count")
    op.drop_column("users", "evidence_check_day")
