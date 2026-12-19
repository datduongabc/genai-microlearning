"""Keep each module's review questions and their generation job."""

from alembic import op

revision = "0066_review_sets"
down_revision = "0065_media_moodle"
branch_labels = None
depends_on = None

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


def _job_views(*, review: bool):
    failures, retry = _OPEN_FAILURES, _RETRY
    if review:
        failures = failures.replace(
            "AND n.created_at > j.created_at",
            "AND n.payload->>'review_set_id' IS NOT DISTINCT FROM j.payload->>'review_set_id' "
            "AND n.created_at > j.created_at",
        )
        retry = retry.replace(
            "ELSIF v_type = 'video_script'",
            """ELSIF v_type = 'review_generation' AND v_payload ? 'review_set_id' THEN
            UPDATE review_sets SET status = 'generating', error = NULL, updated_at = now()
            WHERE id = (v_payload->>'review_set_id')::uuid AND status = 'failed';
        ELSIF v_type = 'video_script'""",
        )
    op.execute(failures.format(superseded="AND NOT j.superseded"))
    op.execute(retry.format(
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


def upgrade():
    op.execute("ALTER TYPE jobtype ADD VALUE IF NOT EXISTS 'review_generation'")
    op.execute("""
        ALTER TABLE modules ADD CONSTRAINT uq_modules_id_course_id UNIQUE (id, course_id);
        CREATE TABLE review_sets (
            id uuid PRIMARY KEY,
            course_id uuid NOT NULL REFERENCES courses ON DELETE CASCADE,
            module_id uuid NOT NULL UNIQUE,
            status mediastatus NOT NULL DEFAULT 'generating',
            concepts jsonb NOT NULL,
            questions jsonb NOT NULL DEFAULT '[]',
            draft_version integer NOT NULL DEFAULT 1,
            published_at timestamptz,
            model_alias varchar NOT NULL,
            output_language varchar NOT NULL,
            cost jsonb NOT NULL DEFAULT '{}',
            served_models jsonb NOT NULL DEFAULT '[]',
            error text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT review_sets_module_course_fkey FOREIGN KEY (module_id, course_id)
                REFERENCES modules (id, course_id) ON DELETE CASCADE
        );
        CREATE INDEX ix_review_sets_course_id ON review_sets (course_id);
        ALTER TABLE review_sets ENABLE ROW LEVEL SECURITY;
        GRANT SELECT, INSERT, UPDATE, DELETE ON review_sets TO app_runtime;
        CREATE POLICY review_sets_authors ON review_sets TO app_runtime
            USING (course_id IN (SELECT app_authored_course_ids()));
        GRANT SELECT, INSERT, UPDATE, DELETE ON review_sets TO app_worker;
        CREATE POLICY worker_processes_every_tenant ON review_sets TO app_worker USING (true);
    """)
    _job_views(review=True)


def downgrade():
    _job_views(review=False)
    op.execute("DELETE FROM jobs WHERE job_type::text = 'review_generation'")
    op.drop_table("review_sets")
    op.drop_constraint("uq_modules_id_course_id", "modules", type_="unique")
    # PostgreSQL cannot remove an enum value in place.
