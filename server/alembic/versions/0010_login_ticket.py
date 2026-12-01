"""One-use browser login links and Telegram display names."""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("telegram_identity", sa.Column("display_name", sa.String(64)))
    op.create_table(
        "login_ticket",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column(
            "user_id", sa.UUID(), sa.ForeignKey("user.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("return_to", sa.String(200), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_login_ticket_user_id", "login_ticket", ["user_id"])


def downgrade() -> None:
    op.drop_table("login_ticket")
    op.drop_column("telegram_identity", "display_name")
