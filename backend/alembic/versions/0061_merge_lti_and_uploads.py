"""Merge the LTI authority and upload lifecycle migration heads."""

revision = "0061_merge_lti_and_uploads"
down_revision = ("0060_lti_course_authority", "0060_uploads_and_job_lifecycle")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
