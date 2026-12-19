"""Expose course authors' class results without exposing individual answers."""

from alembic import op

revision = "0068_class_results"
down_revision = "0067_review_answers"
branch_labels = None
depends_on = None

MIN_STUDENTS = 5


def upgrade():
    op.execute(f"""
        CREATE FUNCTION course_class_results(p_course_id uuid)
        RETURNS TABLE (
            min_students integer, module_id uuid, title varchar, document_id uuid, filename varchar,
            sub_objectives jsonb, has_review_set boolean, quiz jsonb, review jsonb, progress jsonb
        )
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
            WITH authorized AS (
                SELECT p_course_id AS course_id
                WHERE p_course_id IN (SELECT app_authored_course_ids())
            ),
            published AS (
                SELECT p.*, max(p.created_at) OVER (PARTITION BY p.module_id) AS latest_publish
                FROM published_questions p JOIN authorized USING (course_id)
            ),
            sets AS (
                SELECT r.id, r.module_id, r.questions FROM review_sets r JOIN authorized USING (course_id)
            ),
            review_questions AS (
                SELECT s.id AS set_id, s.module_id, CAST(q.value->>'id' AS uuid) AS id,
                       q.value->>'target' AS target, q.value->>'stem' AS stem,
                       q.value->'choices' AS choices, q.ordinality
                FROM sets s CROSS JOIN LATERAL jsonb_array_elements(s.questions) WITH ORDINALITY AS q
            ),
            review_totals AS (
                SELECT module_id, target, count(*) AS total FROM review_questions GROUP BY module_id, target
            ),
            current_quiz AS (
                SELECT DISTINCT ON (p.module_id, p.target) p.*
                FROM published p JOIN modules m ON (m.id, m.course_id) = (p.module_id, p.course_id)
                WHERE p.component = 'quiz' AND p.target IS NOT NULL
                  AND (m.sub_objectives ? p.target OR p.created_at = p.latest_publish
                       OR EXISTS (SELECT 1 FROM review_totals t WHERE (t.module_id, t.target) = (p.module_id, p.target)))
                ORDER BY p.module_id, p.target, p.created_at DESC, p.position, p.id
            ),
            -- New Moodle activities keep their own keys even when they ask the same question.
            first_quiz AS (
                SELECT DISTINCT ON (q.id, a.user_id) q.id, q.module_id, q.target, a.user_id, a.correct, a.choice
                FROM current_quiz q
                JOIN published p ON (p.module_id, p.target, p.stem, p.choices, p.correct_index)
                                   = (q.module_id, q.target, q.stem, q.choices, q.correct_index)
                                AND p.component = 'quiz'
                JOIN quiz_answers a ON a.published_question_id = p.id
                ORDER BY q.id, a.user_id, a.answered_at, a.attempt_id
            ),
            current_review_answers AS (
                SELECT q.id, q.module_id, q.target, a.user_id, a.correct, a.choice
                FROM review_questions q JOIN review_answers a ON (a.review_set_id, a.question_id) = (q.set_id, q.id)
            ),
            question_choices AS (
                SELECT 'quiz' AS kind, id, choices FROM current_quiz
                UNION ALL
                SELECT 'review', id, choices FROM review_questions
            ),
            answers AS (
                SELECT 'quiz' AS kind, id, correct, choice FROM first_quiz
                UNION ALL
                SELECT 'review', id, correct, choice FROM current_review_answers
            ),
            question_counts AS (
                SELECT kind, id, count(*) AS students, count(*) FILTER (WHERE NOT correct) AS wrong
                FROM answers GROUP BY kind, id HAVING count(*) >= {MIN_STUDENTS}
            ),
            wrong_choices AS (
                SELECT a.kind, a.id, a.choice, count(*) AS tally
                FROM answers a JOIN question_counts c USING (kind, id) JOIN question_choices q USING (kind, id)
                WHERE NOT a.correct AND a.choice >= 0 AND q.choices->>a.choice IS NOT NULL
                GROUP BY a.kind, a.id, a.choice
            ),
            top_wrong AS (
                SELECT DISTINCT ON (kind, id) kind, id, choice, tally
                FROM wrong_choices ORDER BY kind, id, tally DESC, choice
            ),
            question_stats AS (
                SELECT c.kind, c.id, jsonb_build_object(
                    'students', c.students, 'wrong', c.wrong, 'top_wrong',
                    CASE WHEN w.tally IS NOT NULL THEN jsonb_build_object('text', q.choices->>w.choice, 'count', w.tally) END
                ) AS stats
                FROM question_counts c JOIN question_choices q USING (kind, id) LEFT JOIN top_wrong w USING (kind, id)
            ),
            -- Same mastery threshold as learn_reviews.concept_state. Mastery can finish a review early.
            mastered AS (
                SELECT a.module_id, a.target, a.user_id, 3 * count(*) FILTER (WHERE a.correct) >= 2 * t.total AS mastered
                FROM current_review_answers a JOIN review_totals t USING (module_id, target)
                GROUP BY a.module_id, a.target, a.user_id, t.total
                HAVING count(*) = t.total OR 3 * count(*) FILTER (WHERE a.correct) >= 2 * t.total
            ),
            concept_counts AS (
                SELECT m.module_id, m.target, count(*) AS finished, count(*) FILTER (WHERE m.mastered) AS mastered,
                       count(q.user_id) AS recovery_students, count(q.user_id) FILTER (WHERE m.mastered) AS recovered
                FROM mastered m
                LEFT JOIN first_quiz q ON (q.module_id, q.target, q.user_id) = (m.module_id, m.target, m.user_id)
                                     AND NOT q.correct
                GROUP BY m.module_id, m.target HAVING count(*) >= {MIN_STUDENTS}
            ),
            quiz_by_module AS (
                SELECT q.module_id, jsonb_object_agg(q.target, jsonb_build_object('stem', q.stem, 'stats', s.stats)) AS quiz
                FROM current_quiz q LEFT JOIN question_stats s ON s.kind = 'quiz' AND s.id = q.id
                GROUP BY q.module_id
            ),
            review_by_module AS (
                SELECT q.module_id, jsonb_agg(jsonb_build_object(
                    'target', q.target, 'id', q.id, 'stem', q.stem, 'stats', s.stats
                ) ORDER BY q.ordinality) AS review
                FROM review_questions q LEFT JOIN question_stats s ON s.kind = 'review' AND s.id = q.id
                GROUP BY q.module_id
            ),
            progress_by_module AS (
                SELECT module_id, jsonb_object_agg(target, jsonb_build_object(
                    'finished', jsonb_build_object('students', finished, 'mastered', mastered),
                    'recovered', CASE WHEN recovery_students >= {MIN_STUDENTS}
                        THEN jsonb_build_object('students', recovery_students, 'mastered', recovered) END
                )) AS progress
                FROM concept_counts GROUP BY module_id
            ),
            reported_modules AS (
                SELECT module_id FROM published WHERE component = 'quiz'
                UNION
                SELECT module_id FROM sets
            )
            SELECT {MIN_STUDENTS}, m.id, m.title, d.id, d.filename, m.sub_objectives, s.id IS NOT NULL,
                   q.quiz, r.review, p.progress
            FROM authorized a
            LEFT JOIN reported_modules rm ON true
            LEFT JOIN modules m ON (m.id, m.course_id) = (rm.module_id, a.course_id)
            LEFT JOIN documents d ON (d.id, d.course_id) = (m.document_id, m.course_id)
            LEFT JOIN sets s ON s.module_id = m.id
            LEFT JOIN quiz_by_module q ON q.module_id = m.id
            LEFT JOIN review_by_module r ON r.module_id = m.id
            LEFT JOIN progress_by_module p ON p.module_id = m.id
        $$;
        REVOKE ALL ON FUNCTION course_class_results(uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION course_class_results(uuid) TO app_runtime;
    """)


def downgrade():
    op.execute("DROP FUNCTION course_class_results(uuid)")
