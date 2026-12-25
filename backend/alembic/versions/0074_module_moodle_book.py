"""modules.moodle_course_id, moodle_cmid: the Moodle Book of the last publish, so the lesson can be updated in place.

As flashcard_sets and videos have them. Modules published before keep NULL: only publishing again gives them a Book
that can be updated.
"""
import sqlalchemy as sa

from alembic import op

revision = "0074_module_moodle_book"
down_revision = "0073_publish_claim"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("modules", sa.Column("moodle_course_id", sa.Integer(), nullable=True))
    op.add_column("modules", sa.Column("moodle_cmid", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("modules", "moodle_cmid")
    op.drop_column("modules", "moodle_course_id")
