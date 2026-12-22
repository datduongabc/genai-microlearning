"""modules.moodle_publishing_until: a running publish says so in the row.

A publish kept others out with an advisory lock, which lives in a transaction, so it held a database connection
for as long as Moodle took to answer. A time in the row needs no connection, and ends by itself if the task dies.
"""
import sqlalchemy as sa

from alembic import op

revision = "0073_publish_claim"
down_revision = "0072_operations_records"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("modules", sa.Column("moodle_publishing_until", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("modules", "moodle_publishing_until")
