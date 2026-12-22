"""Says which RAG packets are the version a lecturer reviewed.

A study can compare a lecturer's own module with one made with the system, and what a lecturer
publishes is their edited version, not the first draft. Both are the rag_llm packet of a pair, so the
packet says which of the two it holds. Packets loaded before this are all first drafts.
"""
import sqlalchemy as sa

from alembic import op

revision = "0071_reviewed_study_items"
down_revision = "0070_evidence_check_limit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("study_items", sa.Column("reviewed", sa.Boolean(), nullable=False, server_default="false"))


def downgrade() -> None:
    op.drop_column("study_items", "reviewed")
