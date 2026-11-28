"""Keep deleted CVs, interviews, reports and their jobs as inactive records."""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("cv", "session", "report", "job"):
        op.add_column(table, sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    for table in ("job", "report", "session", "cv"):
        op.drop_column(table, "deleted_at")
