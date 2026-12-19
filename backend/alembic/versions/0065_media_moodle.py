"""Remember the Moodle activity for each published media item."""

import sqlalchemy as sa

from alembic import op

revision = "0065_media_moodle"
down_revision = "0064_quiz_results"
branch_labels = None
depends_on = None

TABLES = ("flashcard_sets", "videos")


def upgrade():
    # The existing table grants cover these columns. RLS still limits writes to course authors.
    for table in TABLES:
        op.add_column(table, sa.Column("moodle_course_id", sa.Integer()))
        op.add_column(table, sa.Column("moodle_cmid", sa.Integer()))


def downgrade():
    for table in TABLES:
        op.drop_column(table, "moodle_cmid")
        op.drop_column(table, "moodle_course_id")
