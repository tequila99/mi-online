"""Tiers, profile language and launch-time quota reservations."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

FREE_ID = "00000000-0000-0000-0000-000000000001"


def upgrade() -> None:
    op.create_table(
        "tier",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("code", sa.String(32), nullable=False, unique=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("daily_minutes", sa.Integer(), nullable=False),
        sa.Column("max_session_minutes", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("daily_minutes > 0", name="daily_minutes_positive"),
        sa.CheckConstraint("max_session_minutes > 0", name="max_session_minutes_positive"),
    )
    op.execute(
        sa.text(
            "INSERT INTO tier (id, code, name, daily_minutes, max_session_minutes) "
            f"VALUES ('{FREE_ID}', 'free', 'Free', 10, 10)"
        )
    )
    op.add_column("user", sa.Column("tier_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.execute(sa.text(f"UPDATE \"user\" SET tier_id = '{FREE_ID}'"))
    op.alter_column("user", "tier_id", nullable=False)
    op.create_foreign_key("fk_user_tier_id_tier", "user", "tier", ["tier_id"], ["id"])
    op.add_column("user", sa.Column("language", sa.String(8), nullable=True))
    op.create_check_constraint("language_valid", "user", "language IN ('ru', 'en')")
    op.add_column("session", sa.Column("reserved_at", sa.DateTime(timezone=True), nullable=True))
    op.execute(sa.text("UPDATE session SET reserved_at = started_at WHERE started_at IS NOT NULL"))
    op.create_index("ix_session_user_id_reserved_at", "session", ["user_id", "reserved_at"])


def downgrade() -> None:
    op.drop_index("ix_session_user_id_reserved_at", table_name="session")
    op.drop_column("session", "reserved_at")
    op.drop_constraint(op.f("ck_user_language_valid"), "user", type_="check")
    op.drop_column("user", "language")
    op.drop_constraint("fk_user_tier_id_tier", "user", type_="foreignkey")
    op.drop_column("user", "tier_id")
    op.drop_table("tier")
