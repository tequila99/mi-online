"""Administrative blocks and transactional audit."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0013_admin_blocks"
down_revision = "0012_personal_tokens"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_block",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column(
            "user_id", sa.UUID(), sa.ForeignKey("user.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("created_by", sa.UUID(), sa.ForeignKey("user.id", ondelete="SET NULL")),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("internal_note", sa.Text(), nullable=False),
        sa.Column("public_reason", sa.Text()),
        sa.Column("lifted_at", sa.DateTime(timezone=True)),
        sa.Column("lifted_by", sa.UUID(), sa.ForeignKey("user.id", ondelete="SET NULL")),
        sa.Column("lift_note", sa.Text()),
        sa.CheckConstraint(
            "expires_at IS NULL OR expires_at > created_at", name="expires_after_created"
        ),
    )
    op.create_index("ix_user_block_history", "user_block", ["user_id", sa.text("created_at DESC")])
    op.create_index(
        "ix_user_block_active",
        "user_block",
        ["user_id"],
        postgresql_where=sa.text("lifted_at IS NULL"),
    )
    op.create_table(
        "admin_audit",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("actor_id", sa.UUID(), sa.ForeignKey("user.id", ondelete="SET NULL")),
        sa.Column("token_prefix", sa.String(16), nullable=False),
        sa.Column("action", sa.String(48), nullable=False),
        sa.Column("target_type", sa.String(16), nullable=False),
        sa.Column("target_id", sa.String(64), nullable=False),
        sa.Column("before", postgresql.JSONB(none_as_null=True)),
        sa.Column("after", postgresql.JSONB(none_as_null=True)),
    )
    op.create_index("ix_admin_audit_at_id", "admin_audit", [sa.text("at DESC"), "id"])
    op.create_index(
        "ix_admin_audit_target", "admin_audit", ["target_type", "target_id", sa.text("at DESC")]
    )


def downgrade() -> None:
    op.drop_table("admin_audit")
    op.drop_table("user_block")
