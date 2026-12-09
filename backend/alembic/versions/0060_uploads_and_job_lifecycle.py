"""Seal completed uploads, persist file deletion work, and track job completion."""

import sqlalchemy as sa

from alembic import op

revision = "0060_uploads_and_job_lifecycle"
down_revision = "0059_learner_source_places"
branch_labels = None
depends_on = None


_BLIND_FILES = """
    CREATE VIEW blind_study_files WITH (security_barrier = true) AS
    SELECT f.id, f.study_id, f.filename, f.size{extra} FROM study_files f
    WHERE f.status = 'ready' AND study_invited(f.study_id)
      AND EXISTS (SELECT 1 FROM study_items i WHERE i.reference_file_id = f.id
                  AND study_item_assigned(i.study_id, COALESCE(i.pair_id, i.id)::text))
"""

_OPEN_FAILURES = """
    CREATE OR REPLACE VIEW open_failed_jobs AS
    SELECT j.id, j.job_type, j.step, j.attempts, j.max_attempts, j.last_error, j.created_at,
           j.module_id, j.document_id, d.filename AS document_filename, c.name AS course_name,
           c.owner_id, u.name AS owner_name, u.email AS owner_email, j.system_failure
    FROM jobs j JOIN documents d ON d.id = j.document_id
    JOIN courses c ON c.id = d.course_id JOIN users u ON u.id = c.owner_id
    WHERE j.status = 'failed' {superseded}
      AND NOT EXISTS (SELECT 1 FROM jobs n WHERE n.document_id = j.document_id
                      AND n.job_type = j.job_type
                      AND n.payload->>'flashcard_set_id' IS NOT DISTINCT FROM j.payload->>'flashcard_set_id'
                      AND n.payload->>'video_id' IS NOT DISTINCT FROM j.payload->>'video_id'
                      AND n.created_at > j.created_at)
"""

_RETRY = """
    CREATE OR REPLACE FUNCTION retry_failed_job(p_job_id uuid) RETURNS boolean LANGUAGE plpgsql
    SECURITY DEFINER SET search_path = public, pg_temp AS $$
    DECLARE v_document uuid; v_type jobtype; v_payload jsonb;
    v_caller uuid := NULLIF(current_setting('app.current_user_id', true), '')::uuid;
    BEGIN
        {lock}
        SELECT f.document_id, f.job_type INTO v_document, v_type FROM open_failed_jobs f
        WHERE f.id = p_job_id AND ({author} OR (current_user_is_admin() AND f.system_failure));
        IF NOT FOUND THEN RETURN false; END IF;
        UPDATE jobs SET status = 'queued', attempts = 0, run_after = now(), locked_at = NULL, locked_by = NULL
        WHERE id = p_job_id AND status = 'failed' RETURNING payload INTO v_payload;
        IF NOT FOUND THEN RETURN false; END IF;
        IF v_type = 'document_pipeline' THEN
            UPDATE documents SET status = 'processing' WHERE id = v_document AND status = 'failed';
        ELSIF v_type = 'flashcard_generation' AND v_payload ? 'flashcard_set_id' THEN
            UPDATE flashcard_sets SET status = 'generating'
            WHERE id = (v_payload->>'flashcard_set_id')::uuid AND status = 'failed';
        ELSIF v_type = 'video_script' AND v_payload ? 'video_id' THEN
            UPDATE videos SET status = 'generating', error = NULL
            WHERE id = (v_payload->>'video_id')::uuid AND status = 'failed';
        END IF;
        RETURN true;
    END $$
"""


def upgrade():
    op.add_column("documents", sa.Column("storage_key", sa.Text(), nullable=True))
    op.add_column("study_files", sa.Column("storage_key", sa.Text(), nullable=True))
    op.execute(_BLIND_FILES.replace("CREATE VIEW", "CREATE OR REPLACE VIEW").format(extra=", f.storage_key"))

    op.create_table(
        "file_deletions",
        sa.Column("store", sa.Text(), primary_key=True),
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("not_before", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("store IN ('uploads', 'study_files', 'media')", name="ck_file_deletions_store"),
    )
    op.create_index("ix_file_deletions_not_before", "file_deletions", ["not_before"])
    op.execute("GRANT INSERT ON file_deletions TO app_runtime")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON file_deletions TO app_worker")

    op.add_column("jobs", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("jobs", sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("jobs", sa.Column("superseded", sa.Boolean(), server_default=sa.false(), nullable=False))
    # Older rows have no reliable end time. Give them a full retention window from this migration.
    op.execute("UPDATE jobs SET finished_at = now() WHERE status IN ('done', 'failed')")
    op.execute("""
        CREATE FUNCTION stamp_job_finished_at() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.status NOT IN ('done', 'failed') THEN
                NEW.finished_at := NULL;
            ELSIF TG_OP = 'INSERT' THEN
                NEW.finished_at := COALESCE(NEW.finished_at, clock_timestamp());
            ELSIF NEW.status IS DISTINCT FROM OLD.status THEN
                NEW.finished_at := clock_timestamp();
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER stamp_job_finished_at BEFORE INSERT OR UPDATE OF status ON jobs
        FOR EACH ROW EXECUTE FUNCTION stamp_job_finished_at()
    """)
    op.execute(_OPEN_FAILURES.format(superseded="AND NOT j.superseded"))
    op.execute(_RETRY.format(
        author="EXISTS (SELECT 1 FROM documents d WHERE d.id = f.document_id "
               "AND d.course_id IN (SELECT app_authored_course_ids()))",
        # Check permissions again after any wait on a competing retry or delete.
        lock="""
        IF NOT EXISTS (SELECT 1 FROM open_failed_jobs f WHERE f.id = p_job_id AND
            ((current_user_is_admin() AND f.system_failure)
             OR EXISTS (SELECT 1 FROM documents d WHERE d.id = f.document_id
                        AND d.course_id IN (SELECT app_authored_course_ids()))))
        THEN RETURN false; END IF;
        PERFORM id FROM jobs WHERE id = p_job_id AND status = 'failed' FOR UPDATE;
        IF NOT FOUND THEN RETURN false; END IF;
        """,
    ))
    op.execute("""
        CREATE FUNCTION lock_upload_course(p_course_id uuid) RETURNS boolean LANGUAGE sql
        SECURITY DEFINER SET search_path = public, pg_temp AS $$
            SELECT true FROM courses WHERE id = p_course_id
              AND id IN (SELECT app_authored_course_ids())
            FOR UPDATE
        $$
    """)
    op.execute("REVOKE ALL ON FUNCTION lock_upload_course(uuid) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION lock_upload_course(uuid) TO app_runtime")


def downgrade():
    op.execute("DROP FUNCTION lock_upload_course(uuid)")
    op.execute(_RETRY.format(author="f.owner_id = v_caller", lock=""))
    op.execute(_OPEN_FAILURES.format(superseded=""))
    op.execute("DROP TRIGGER stamp_job_finished_at ON jobs")
    op.execute("DROP FUNCTION stamp_job_finished_at()")
    op.drop_column("jobs", "superseded")
    op.drop_column("jobs", "finished_at")
    op.drop_column("jobs", "started_at")
    op.drop_table("file_deletions")
    op.execute("DROP VIEW blind_study_files")
    op.execute(_BLIND_FILES.format(extra=""))
    op.execute("GRANT SELECT ON blind_study_files TO app_runtime")
    op.drop_column("study_files", "storage_key")
    op.drop_column("documents", "storage_key")
