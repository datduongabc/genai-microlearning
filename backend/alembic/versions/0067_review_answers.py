"""Record the learner's first review answer and expose published review material."""

from alembic import op

revision = "0067_review_answers"
down_revision = "0066_review_sets"
branch_labels = None
depends_on = None

_ME = "NULLIF(current_setting('app.current_user_id', true), '')::uuid"
_MEMBER = "(SELECT app_member_course_ids())"
_PUBLISHED = """(EXISTS (SELECT 1 FROM flashcard_sets f WHERE f.document_id = {d}.id AND f.published_at IS NOT NULL)
             OR EXISTS (SELECT 1 FROM videos v WHERE v.document_id = {d}.id AND v.published_at IS NOT NULL){review})"""

_ERASE_USER = """
        CREATE OR REPLACE FUNCTION erase_user(p_user_id uuid) RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE
            v_email text;
        BEGIN
            IF NOT current_user_is_admin() THEN
                RAISE EXCEPTION 'erase_user: caller is not an administrator' USING ERRCODE = '42501';
            END IF;
            PERFORM pg_advisory_xact_lock(hashtextextended('moodle-quiz-results-write', 0));
            SELECT lower(email) INTO v_email FROM users WHERE id = p_user_id AND NOT is_admin FOR UPDATE;
            IF v_email IS NULL THEN
                RETURN 'not_found';
            END IF;
            IF EXISTS (SELECT 1 FROM courses WHERE owner_id = p_user_id) THEN
                RETURN 'owns_courses';
            END IF;
            DELETE FROM quiz_answers WHERE user_id = p_user_id;
            DELETE FROM quiz_result_cursors WHERE user_id = p_user_id;
{review_answers}            DELETE FROM chat_sessions WHERE user_id = p_user_id;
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


def _document_access(*, review: bool):
    def accessible(document: str) -> str:
        extra = (
            f" OR EXISTS (SELECT 1 FROM published_review_modules({document}.course_id) m "
            f"WHERE m.document_id = {document}.id)" if review else ""
        )
        return _PUBLISHED.format(d=document, review=extra)

    op.execute("DROP POLICY documents_member_read ON documents")
    op.execute(f"""
        CREATE POLICY documents_member_read ON documents FOR SELECT USING (
            course_id IN {_MEMBER} AND (learner_access OR {accessible('documents')})
        );
        CREATE OR REPLACE FUNCTION learner_chunk_places(document uuid, ids uuid[])
        RETURNS TABLE (id uuid, source_ref text)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
            SELECT c.id, c.source_ref FROM chunks c JOIN documents d ON d.id = c.document_id
             WHERE c.document_id = document AND c.id = ANY(ids)
               AND d.course_id IN {_MEMBER}
               AND (d.learner_access OR {accessible('d')})
        $$;
    """)


def upgrade():
    op.execute(f"""
        CREATE TABLE review_answers (
            review_set_id uuid NOT NULL REFERENCES review_sets ON DELETE CASCADE,
            question_id uuid NOT NULL,
            user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
            target text NOT NULL,
            choice smallint NOT NULL CONSTRAINT review_answers_choice_check CHECK (choice BETWEEN 0 AND 3),
            correct boolean NOT NULL,
            answered_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (user_id, question_id)
        );
        CREATE INDEX ix_review_answers_review_set_id ON review_answers (review_set_id);
        ALTER TABLE review_answers ENABLE ROW LEVEL SECURITY;
        GRANT SELECT, INSERT ON review_answers TO app_runtime;
        CREATE POLICY review_answers_own_reads ON review_answers FOR SELECT TO app_runtime
            USING (user_id = {_ME});
        CREATE POLICY review_answers_learner_inserts ON review_answers FOR INSERT TO app_runtime
            WITH CHECK (user_id = {_ME} AND EXISTS (
                SELECT 1 FROM review_sets r
                JOIN course_members cm ON cm.course_id = r.course_id
                JOIN courses c ON c.id = r.course_id
                WHERE r.id = review_set_id AND r.status = 'draft' AND r.published_at IS NOT NULL
                  AND cm.user_id = {_ME} AND cm.role = 'learner' AND c.owner_id <> {_ME}
            ));
        CREATE POLICY review_sets_member_read ON review_sets FOR SELECT TO app_runtime
            USING (course_id IN {_MEMBER} AND status = 'draft' AND published_at IS NOT NULL);
        CREATE POLICY published_questions_answered_reads ON published_questions FOR SELECT TO app_runtime
            USING (EXISTS (
                SELECT 1 FROM quiz_answers a WHERE a.published_question_id = published_questions.id
                  AND a.user_id = {_ME}
            ));
    """)
    # Exposing module rows would also expose their components and question keys through existing policies.
    op.execute(f"""
        CREATE FUNCTION published_review_modules(p_course_id uuid)
        RETURNS TABLE (review_set_id uuid, module_title varchar, document_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
            SELECT r.id, m.title, m.document_id
              FROM review_sets r JOIN modules m ON m.id = r.module_id
             WHERE r.course_id = p_course_id AND r.status = 'draft' AND r.published_at IS NOT NULL
               AND (p_course_id IN {_MEMBER} OR p_course_id IN (SELECT app_authored_course_ids()))
        $$;
        REVOKE ALL ON FUNCTION published_review_modules(uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION published_review_modules(uuid) TO app_runtime;
    """)
    _document_access(review=True)
    op.execute(_ERASE_USER.format(review_answers="            DELETE FROM review_answers WHERE user_id = p_user_id;\n"))


def downgrade():
    op.execute(_ERASE_USER.format(review_answers=""))
    _document_access(review=False)
    op.execute("DROP FUNCTION published_review_modules(uuid)")
    op.execute("DROP POLICY published_questions_answered_reads ON published_questions")
    op.execute("DROP POLICY review_sets_member_read ON review_sets")
    op.drop_table("review_answers")
