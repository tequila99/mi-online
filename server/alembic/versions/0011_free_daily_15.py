"""Raise the Free daily allowance to 15 minutes."""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text("UPDATE tier SET daily_minutes = 15 WHERE code = 'free' AND daily_minutes = 10")
    )


def downgrade() -> None:
    op.execute(
        sa.text("UPDATE tier SET daily_minutes = 10 WHERE code = 'free' AND daily_minutes = 15")
    )
