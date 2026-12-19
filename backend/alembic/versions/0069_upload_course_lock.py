"""Serialize upload completions while allowing foreign key checks on the course."""

from alembic import op

revision = "0069_upload_course_lock"
down_revision = "0068_class_results"
branch_labels = None
depends_on = None

_LOCK_UPLOAD_COURSE = """
    CREATE OR REPLACE FUNCTION lock_upload_course(p_course_id uuid) RETURNS boolean LANGUAGE sql
    SECURITY DEFINER SET search_path = public, pg_temp AS $$
        SELECT true FROM courses WHERE id = p_course_id
          AND id IN (SELECT app_authored_course_ids())
        {lock}
    $$
"""


def upgrade():
    # A child insert can hold the document while checking its course foreign key.
    op.execute(_LOCK_UPLOAD_COURSE.format(lock="FOR NO KEY UPDATE"))


def downgrade():
    op.execute(_LOCK_UPLOAD_COURSE.format(lock="FOR UPDATE"))
