"""Remember the upload's transcription consent and reserve active document hashes.

Revision ID: 0062_ingestion_consent_and_hash
Revises: 0061_merge_lti_and_uploads
"""

import sqlalchemy as sa

from alembic import op

revision = "0062_ingestion_consent_and_hash"
down_revision = "0061_merge_lti_and_uploads"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("documents", sa.Column("allow_external_transcription", sa.Boolean(),
                                         nullable=False, server_default=sa.false()))
    op.add_column("documents", sa.Column("legacy_hash_duplicate", sa.Boolean(),
                                         nullable=False, server_default=sa.false()))
    # Retain existing documents and their references. New uploads also check these old hashes.
    op.execute("""
        WITH copies AS (
            SELECT id, row_number() OVER (
                PARTITION BY course_id, content_sha256 ORDER BY created_at, id
            ) AS position
            FROM documents
            WHERE content_sha256 IS NOT NULL AND status <> 'failed'
        )
        UPDATE documents SET legacy_hash_duplicate = true
        FROM copies WHERE documents.id = copies.id AND copies.position > 1
    """)
    op.create_index("uq_documents_active_course_hash", "documents", ["course_id", "content_sha256"],
                    unique=True, postgresql_where=sa.text("status <> 'failed' AND NOT legacy_hash_duplicate"))


def downgrade():
    op.drop_index("uq_documents_active_course_hash", table_name="documents")
    op.drop_column("documents", "legacy_hash_duplicate")
    op.drop_column("documents", "allow_external_transcription")
