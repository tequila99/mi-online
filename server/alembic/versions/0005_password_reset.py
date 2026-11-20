"""Single-use password reset requests."""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("auth_account", sa.Column("reset_id", sa.UUID()))
    op.add_column("auth_account", sa.Column("reset_sent_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("auth_account", "reset_sent_at")
    op.drop_column("auth_account", "reset_id")
