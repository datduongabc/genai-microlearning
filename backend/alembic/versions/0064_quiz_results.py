"""Store published questions and the Moodle attempts that answered them."""

from alembic import op

revision = "0064_quiz_results"
down_revision = "0063_question_blocking"
branch_labels = None
depends_on = None

_ERASE_USER = """
        CREATE OR REPLACE FUNCTION erase_user(p_user_id uuid) RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE
            v_email text;
        BEGIN
            IF NOT current_user_is_admin() THEN
                RAISE EXCEPTION 'erase_user: caller is not an administrator' USING ERRCODE = '42501';
            END IF;
            SELECT lower(email) INTO v_email FROM users WHERE id = p_user_id AND NOT is_admin FOR UPDATE;
            IF v_email IS NULL THEN
                RETURN 'not_found';
            END IF;
            IF EXISTS (SELECT 1 FROM courses WHERE owner_id = p_user_id) THEN
                RETURN 'owns_courses';
            END IF;
            DELETE FROM chat_sessions WHERE user_id = p_user_id;
            DELETE FROM course_members WHERE user_id = p_user_id;
            DELETE FROM lti_identities WHERE user_id = p_user_id;
            DELETE FROM lti_launch_codes WHERE user_id = p_user_id;
            DELETE FROM refresh_tokens WHERE user_id = p_user_id;
            UPDATE studies SET rater_emails = rater_emails - v_email, rater_pairs = rater_pairs - v_email
                WHERE rater_emails ? v_email OR rater_pairs ? v_email;
            UPDATE users SET email = 'erased-' || id || '@invalid', name = 'Tài khoản đã xóa',
                hashed_password = '!', is_active = false, moodle_user_id = NULL,
                moodle_request_id = NULL, moodle_request_email = NULL
                WHERE id = p_user_id;
            RETURN 'erased';
        END $$
"""


def upgrade():
    op.execute("""
        CREATE TABLE published_questions (
            id uuid PRIMARY KEY,
            course_id uuid NOT NULL REFERENCES courses ON DELETE CASCADE,
            module_id uuid NOT NULL REFERENCES modules ON DELETE CASCADE,
            key text NOT NULL UNIQUE,
            component text NOT NULL CHECK (component IN ('quiz', 'practice')),
            position integer NOT NULL,
            target text,
            stem text NOT NULL,
            choices jsonb NOT NULL,
            correct_index integer NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_published_questions_course_id ON published_questions (course_id);
        CREATE INDEX ix_published_questions_module_id ON published_questions (module_id);

        CREATE TABLE quiz_answers (
            published_question_id uuid NOT NULL REFERENCES published_questions ON DELETE CASCADE,
            user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
            attempt_id bigint NOT NULL,
            attempt_number integer NOT NULL,
            correct boolean NOT NULL,
            choice smallint,
            answered_at timestamptz NOT NULL,
            PRIMARY KEY (published_question_id, attempt_id)
        );
        CREATE INDEX ix_quiz_answers_user_id ON quiz_answers (user_id);

        CREATE TABLE quiz_result_cursors (
            user_id uuid PRIMARY KEY REFERENCES users ON DELETE CASCADE,
            moodle_user_id integer NOT NULL,
            after_time bigint NOT NULL DEFAULT 0,
            after_id bigint NOT NULL DEFAULT 0,
            checked_at timestamptz
        );

        GRANT SELECT, INSERT ON published_questions TO app_runtime;
        CREATE POLICY published_questions_author_reads ON published_questions FOR SELECT TO app_runtime
            USING (course_id IN (SELECT app_authored_course_ids()));
        CREATE POLICY published_questions_author_inserts ON published_questions FOR INSERT TO app_runtime
            WITH CHECK (course_id IN (SELECT app_authored_course_ids()));

        GRANT SELECT ON quiz_answers TO app_runtime;
        CREATE POLICY quiz_answers_learner_reads ON quiz_answers FOR SELECT TO app_runtime
            USING (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid);

        GRANT SELECT ON published_questions TO app_worker;
        GRANT SELECT, INSERT, UPDATE ON quiz_answers TO app_worker;
        GRANT SELECT, INSERT, UPDATE, DELETE ON quiz_result_cursors TO app_worker;
        GRANT SELECT (id, moodle_user_id, is_active) ON users TO app_worker;
    """)
    for table in ("published_questions", "quiz_answers", "quiz_result_cursors"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY worker_processes_every_tenant ON {table} TO app_worker USING (true)")

    # Serialize erasure with result writes so a response already in flight cannot restore erased data.
    op.execute(_ERASE_USER.replace(
        "SELECT lower(email)",
        "PERFORM pg_advisory_xact_lock(hashtextextended('moodle-quiz-results-write', 0));\n"
        "            SELECT lower(email)",
    ).replace(
        "DELETE FROM chat_sessions",
        "DELETE FROM quiz_answers WHERE user_id = p_user_id;\n"
        "            DELETE FROM quiz_result_cursors WHERE user_id = p_user_id;\n"
        "            DELETE FROM chat_sessions",
    ))


def downgrade():
    op.execute(_ERASE_USER)
    op.execute("REVOKE SELECT (id, moodle_user_id, is_active) ON users FROM app_worker")
    op.drop_table("quiz_result_cursors")
    op.drop_table("quiz_answers")
    op.drop_table("published_questions")
