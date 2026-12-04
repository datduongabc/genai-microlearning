"""Limit LTI-created ownership and membership to the authority granted by the LMS."""

import sqlalchemy as sa

from alembic import op

revision = "0060_lti_course_authority"
down_revision = "0059_learner_source_places"
branch_labels = None
depends_on = None

_ME = "NULLIF(current_setting('app.current_user_id', true), '')::uuid"
_OWNED = f"owner_id = {_ME}"
_CAN_AUTHOR = f"({_OWNED} AND (lti_owner_role IS NULL OR lti_owner_role = 'teacher'))"

_TRANSFER_COURSE = """
    CREATE OR REPLACE FUNCTION transfer_course(p_course_id uuid, p_new_owner_id uuid, p_keep_previous boolean)
    RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
    DECLARE
        v_previous uuid;
    BEGIN
        IF NOT current_user_is_admin() THEN
            RAISE EXCEPTION 'transfer_course: caller is not an administrator' USING ERRCODE = '42501';
        END IF;
        SELECT owner_id INTO v_previous FROM courses WHERE id = p_course_id FOR UPDATE;
        IF v_previous IS NULL THEN
            RETURN 'course_not_found';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM users WHERE id = p_new_owner_id AND is_active AND can_author) THEN
            RETURN 'owner_not_eligible';
        END IF;
        IF v_previous = p_new_owner_id THEN
            RETURN 'same_owner';
        END IF;
        UPDATE courses SET owner_id = p_new_owner_id{owner_role} WHERE id = p_course_id;
        DELETE FROM course_members WHERE course_id = p_course_id AND user_id = p_new_owner_id;
        IF p_keep_previous THEN
            INSERT INTO course_members (course_id, user_id, source, role)
            VALUES (p_course_id, v_previous, 'transfer', 'teacher')
            ON CONFLICT (course_id, user_id) DO UPDATE SET role = 'teacher'{membership_source};
        END IF;
        RETURN 'transferred';
    END
    $$
"""


def _course_access(owner_check: str, extra_members: str) -> None:
    op.execute(f"""
        CREATE OR REPLACE FUNCTION app_authored_course_ids() RETURNS SETOF uuid
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
            SELECT id FROM courses WHERE {owner_check}
            UNION
            SELECT course_id FROM course_members WHERE user_id = {_ME} AND role = 'teacher'
        $$
    """)
    op.execute(f"""
        CREATE OR REPLACE FUNCTION app_member_course_ids() RETURNS SETOF uuid
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
            SELECT course_id FROM course_members WHERE user_id = {_ME}
            {extra_members}
        $$
    """)


def upgrade() -> None:
    op.add_column("courses", sa.Column("lti_owner_role", sa.String()))
    op.create_check_constraint("ck_courses_lti_owner_role", "courses", "lti_owner_role IN ('teacher', 'learner', 'inactive')")
    # LTI creates the course and its first context in one transaction. Links to existing courses and
    # transfers to a different owner are independent grants.
    op.execute("""
        UPDATE courses c SET lti_owner_role = 'teacher'
        WHERE EXISTS (
            SELECT 1 FROM lti_contexts lc
            JOIN lti_identities li ON li.platform_id = lc.platform_id AND li.user_id = c.owner_id
            WHERE lc.course_id = c.id AND lc.created_at = c.created_at
        )
    """)
    _course_access(_CAN_AUTHOR, f"UNION SELECT id FROM courses WHERE {_OWNED} AND lti_owner_role = 'learner'")

    op.execute("DROP POLICY courses_tenant_isolation ON courses")
    op.execute(f"CREATE POLICY courses_owner_read ON courses FOR SELECT USING "
               f"({_OWNED} AND lti_owner_role IS DISTINCT FROM 'inactive')")
    op.execute(f"CREATE POLICY courses_owner_create ON courses FOR INSERT WITH CHECK ({_CAN_AUTHOR})")
    op.execute(f"CREATE POLICY courses_owner_update ON courses FOR UPDATE USING ({_CAN_AUTHOR})")
    op.execute(f"CREATE POLICY courses_owner_delete ON courses FOR DELETE USING ({_CAN_AUTHOR})")

    op.execute("REVOKE UPDATE ON courses FROM app_runtime")
    op.execute("GRANT UPDATE (id, name, owner_id, moodle_course_id, created_at) ON courses TO app_runtime")
    op.execute("GRANT UPDATE (lti_owner_role) ON courses TO app_worker")
    op.execute("GRANT UPDATE (role) ON course_members TO app_worker")
    # A validated launch can restore an inactive owner whose course is invisible under request RLS.
    op.execute(f"""
        CREATE FUNCTION set_lti_owner_role(p_course_id uuid, p_role text) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
            UPDATE courses SET lti_owner_role = p_role
            WHERE id = p_course_id AND {_OWNED}
              AND lti_owner_role IS NOT NULL AND p_role IN ('teacher', 'learner');
            RETURN FOUND;
        END
        $$
    """)
    op.execute("REVOKE ALL ON FUNCTION set_lti_owner_role(uuid, text) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION set_lti_owner_role(uuid, text) TO app_runtime")
    op.execute(_TRANSFER_COURSE.format(owner_role=", lti_owner_role = NULL", membership_source=", source = 'transfer'"))


def downgrade() -> None:
    op.execute(_TRANSFER_COURSE.format(owner_role="", membership_source=""))
    op.execute("DROP FUNCTION set_lti_owner_role(uuid, text)")
    op.execute("REVOKE UPDATE (role) ON course_members FROM app_worker")
    op.execute("REVOKE UPDATE (lti_owner_role) ON courses FROM app_worker")
    op.execute("REVOKE UPDATE (id, name, owner_id, moodle_course_id, created_at) ON courses FROM app_runtime")
    op.execute("GRANT UPDATE ON courses TO app_runtime")
    for action in ("read", "create", "update", "delete"):
        op.execute(f"DROP POLICY courses_owner_{action} ON courses")
    op.execute(f"CREATE POLICY courses_tenant_isolation ON courses USING ({_OWNED})")
    _course_access(_OWNED, "")
    op.drop_constraint("ck_courses_lti_owner_role", "courses")
    op.drop_column("courses", "lti_owner_role")
