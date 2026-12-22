"""Records that let operators trace and expire data.

chunks.embedding_model: which model made a vector. Vectors of two models cannot be compared, and until now
nothing said which one a stored vector came from, so a changed model searched the old ones and returned
unrelated passages without an error. Every vector stored so far was made by Gemini Embedding 001: 0053
cleared the older ones when it replaced the model.

jobs.request_id: the request that queued a job, so its log lines can be found from that request.

app_purge_old_chats: deletes chat messages past settings.chat_retention_days. The worker reads files from
strangers and is exempt from row level security, so it has no right on the chat tables (0025). It gets this
one function instead: it cannot read a message through it, nor delete one of the last day.
"""
import sqlalchemy as sa

from alembic import op

revision = "0072_operations_records"
down_revision = "0071_reviewed_study_items"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("chunks", sa.Column("embedding_model", sa.String(), nullable=True))
    op.execute("UPDATE chunks SET embedding_model = 'gemini-embedding-001' WHERE embedding IS NOT NULL")
    op.create_index("ix_chunks_embedding_model", "chunks", ["embedding_model"])
    op.add_column("jobs", sa.Column("request_id", sa.String(), nullable=True))
    op.create_index("ix_chat_messages_created_at", "chat_messages", ["created_at"])
    op.execute("""
        CREATE FUNCTION app_purge_old_chats(p_days integer) RETURNS bigint
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE
            cutoff timestamptz := now() - make_interval(days => p_days);
            removed bigint;
        BEGIN
            IF p_days IS NULL OR p_days < 1 THEN
                RAISE EXCEPTION 'p_days must be at least 1';
            END IF;
            DELETE FROM chat_messages WHERE created_at < cutoff;
            GET DIAGNOSTICS removed = ROW_COUNT;
            DELETE FROM chat_sessions s WHERE s.created_at < cutoff
                AND NOT EXISTS (SELECT 1 FROM chat_messages m WHERE m.session_id = s.id);
            RETURN removed;
        END $$;
    """)
    op.execute("REVOKE ALL ON FUNCTION app_purge_old_chats(integer) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION app_purge_old_chats(integer) TO app_worker")


def downgrade() -> None:
    op.execute("DROP FUNCTION app_purge_old_chats(integer)")
    op.drop_index("ix_chat_messages_created_at", table_name="chat_messages")
    op.drop_column("jobs", "request_id")
    op.drop_index("ix_chunks_embedding_model", table_name="chunks")
    op.drop_column("chunks", "embedding_model")
