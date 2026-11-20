"""Display names and user-managed CV tags."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("cv", sa.Column("title", sa.String(255)))
    op.add_column("cv", sa.Column("tags", JSONB()))


def downgrade() -> None:
    op.drop_column("cv", "tags")
    op.drop_column("cv", "title")
