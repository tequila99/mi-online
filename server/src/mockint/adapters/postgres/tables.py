"""SQLAlchemy schema. Migrations live in ``server/alembic``; keep them in step with this file."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

_NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=_NAMING)


_now = func.now()


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def _user_fk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), ForeignKey("user.id"), nullable=False, index=True)


def _ts(*, nullable: bool = False) -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=None if nullable else _now)


FREE_TIER_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")


class TierRow(Base):
    __tablename__ = "tier"
    __table_args__ = (
        CheckConstraint("daily_minutes > 0", name="daily_minutes_positive"),
        CheckConstraint("max_session_minutes > 0", name="max_session_minutes_positive"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(128))
    daily_minutes: Mapped[int] = mapped_column(Integer)
    max_session_minutes: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = _ts()


class UserRow(Base):
    __tablename__ = "user"
    __table_args__ = (CheckConstraint("language IN ('ru', 'en')", name="language_valid"),)

    tier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tier.id"), nullable=False)
    language: Mapped[str | None] = mapped_column(String(8))

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    created_at: Mapped[datetime] = _ts()


class CVRow(Base):
    __tablename__ = "cv"

    deleted_at: Mapped[datetime | None] = _ts(nullable=True)

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _user_fk()
    filename: Mapped[str] = mapped_column(String(255))
    title: Mapped[str | None] = mapped_column(String(255))
    tags: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True))
    blob_key: Mapped[str] = mapped_column(Text)
    text: Mapped[str | None] = mapped_column(Text)
    profile: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _ts()


class SessionRow(Base):
    __tablename__ = "session"
    __table_args__ = (Index("ix_session_user_id_reserved_at", "user_id", "reserved_at"),)

    reserved_at: Mapped[datetime | None] = _ts(nullable=True)

    deleted_at: Mapped[datetime | None] = _ts(nullable=True)

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _user_fk()
    cv_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("cv.id", ondelete="SET NULL"))
    config: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16), index=True)
    end_reason: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = _ts()
    started_at: Mapped[datetime | None] = _ts(nullable=True)
    ended_at: Mapped[datetime | None] = _ts(nullable=True)


class TurnRow(Base):
    __tablename__ = "turn"
    __table_args__ = (UniqueConstraint("session_id", "seq"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("session.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = _user_fk()
    seq: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(8))
    text: Mapped[str] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(String(35))
    words: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    audio_key: Mapped[str | None] = mapped_column(Text)
    started_ms: Mapped[int | None] = mapped_column(Integer)
    ended_ms: Mapped[int | None] = mapped_column(Integer)
    interrupted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _ts()


class ReportRow(Base):
    __tablename__ = "report"
    __table_args__ = (UniqueConstraint("session_id"),)

    deleted_at: Mapped[datetime | None] = _ts(nullable=True)

    id: Mapped[uuid.UUID] = _uuid_pk()
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("session.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = _user_fk()
    status: Mapped[str] = mapped_column(String(16), index=True)
    partial: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=_now, onupdate=_now
    )


class ReportVersionRow(Base):
    __tablename__ = "report_version"
    __table_args__ = (UniqueConstraint("report_id", "version"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    report_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("report.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = _user_fk()
    version: Mapped[int] = mapped_column(Integer)
    prompt_version: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(128))
    body: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _ts()


class LevelHistoryRow(Base):
    __tablename__ = "level_history"
    __table_args__ = (
        Index("ix_level_history_user_id_kind_recorded_at", "user_id", "kind", "recorded_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("user.id"), nullable=False)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("session.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16))
    subject: Mapped[str] = mapped_column(String(128))
    value: Mapped[str] = mapped_column(String(64))
    score: Mapped[float | None] = mapped_column(Float)
    recorded_at: Mapped[datetime] = _ts()


class PracticeAttemptRow(Base):
    """Laid down now, used from E2."""

    __tablename__ = "practice_attempt"

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _user_fk()
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("session.id", ondelete="SET NULL")
    )
    prompt: Mapped[str] = mapped_column(Text)
    audio_key: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _ts()


class JobRow(Base):
    __tablename__ = "job"
    __table_args__ = (
        # One live job per dedupe key; a finished one does not block a re-run.
        Index(
            "uq_job_dedupe_key_live",
            "dedupe_key",
            unique=True,
            postgresql_where=text("status IN ('pending', 'running')"),
        ),
        Index("ix_job_status_run_after", "status", "run_after"),
    )

    deleted_at: Mapped[datetime | None] = _ts(nullable=True)

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _user_fk()
    kind: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    dedupe_key: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_now)
    locked_until: Mapped[datetime | None] = _ts(nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _ts()


class AuthAccountRow(Base):
    __tablename__ = "auth_account"

    email: Mapped[str] = mapped_column(String(254), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), unique=True
    )
    password_hash: Mapped[str] = mapped_column(Text)
    verification_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    verification_sent_at: Mapped[datetime] = _ts()
    reset_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reset_sent_at: Mapped[datetime | None] = _ts(nullable=True)


class AuthSessionRow(Base):
    __tablename__ = "auth_session"

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), index=True
    )
    refresh_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class TelegramIdentityRow(Base):
    __tablename__ = "telegram_identity"

    telegram_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), unique=True
    )
    display_name: Mapped[str | None] = mapped_column(String(64))
    username: Mapped[str | None] = mapped_column(String(32))
    language_code: Mapped[str | None] = mapped_column(String(35))
    created_at: Mapped[datetime] = _ts()
    last_login_at: Mapped[datetime] = _ts()


class LoginTicketRow(Base):
    __tablename__ = "login_ticket"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), index=True
    )
    return_to: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = _ts()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = _ts(nullable=True)


class PersonalTokenRow(Base):
    __tablename__ = "personal_token"
    __table_args__ = (
        Index(
            "ix_personal_token_active_user", "user_id", postgresql_where=text("revoked_at IS NULL")
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(64))
    display_prefix: Mapped[str] = mapped_column(String(16))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    scopes: Mapped[list[str]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _ts()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = _ts(nullable=True)
    revoked_at: Mapped[datetime | None] = _ts(nullable=True)


class UserBlockRow(Base):
    __tablename__ = "user_block"
    __table_args__ = (
        CheckConstraint(
            "expires_at IS NULL OR expires_at > created_at", name="expires_after_created"
        ),
        Index("ix_user_block_history", "user_id", text("created_at DESC")),
        Index("ix_user_block_active", "user_id", postgresql_where=text("lifted_at IS NULL")),
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = _ts()
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))
    expires_at: Mapped[datetime | None] = _ts(nullable=True)
    internal_note: Mapped[str] = mapped_column(Text)
    public_reason: Mapped[str | None] = mapped_column(Text)
    lifted_at: Mapped[datetime | None] = _ts(nullable=True)
    lifted_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))
    lift_note: Mapped[str | None] = mapped_column(Text)


class AdminAuditRow(Base):
    __tablename__ = "admin_audit"
    __table_args__ = (
        Index("ix_admin_audit_at_id", text("at DESC"), "id"),
        Index("ix_admin_audit_target", "target_type", "target_id", text("at DESC")),
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    at: Mapped[datetime] = _ts()
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))
    token_prefix: Mapped[str] = mapped_column(String(16))
    action: Mapped[str] = mapped_column(String(48))
    target_type: Mapped[str] = mapped_column(String(16))
    target_id: Mapped[str] = mapped_column(String(64))
    before: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    after: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
