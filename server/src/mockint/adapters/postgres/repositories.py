"""Postgres implementations of the repository ports. One short transaction per call.

Every query filters by ``user_id`` (plan D6): isolation is enforced here until RLS (E5).
"""

import uuid
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    SQLColumnExpression,
    String,
    cast,
    delete,
    exists,
    func,
    or_,
    select,
    true,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased
from sqlalchemy.sql.selectable import Exists

from mockint.adapters.postgres import tables as t
from mockint.adapters.postgres.blocks import ensure_not_blocked, in_force
from mockint.domain.admin import TelegramAccount, UserDetails, UserSummary
from mockint.domain.common import utc_now
from mockint.domain.quota import TierLimit, UserProfile, check_duration, day_bounds, snapshot
from mockint.domain.records import (
    CVRecord,
    InterviewHistoryRecord,
    LevelHistoryRecord,
    ReportRecord,
    ReportStatus,
    ReportVersionRecord,
    SessionRecord,
    SessionStatus,
    TurnRecord,
    UserRecord,
)
from mockint.domain.session import SessionConfigSnapshot
from mockint.domain.transcript import Word
from mockint.ports.repositories import CVNotFoundError, Keyset

type Factory = async_sessionmaker[AsyncSession]


class PostgresUserRepository:
    def __init__(self, factory: Factory) -> None:
        self._factory = factory

    async def ensure(self, user_id: UUID) -> UserRecord:
        async with self._factory.begin() as db:
            await db.execute(
                insert(t.UserRow)
                .values(id=user_id, tier_id=t.FREE_TIER_ID)
                .on_conflict_do_nothing()
            )
            row = await db.get_one(t.UserRow, user_id)
            return UserRecord(id=row.id, created_at=row.created_at)

    async def profile(self, user_id: UUID) -> UserProfile:
        async with self._factory() as db:
            user = await db.get_one(t.UserRow, user_id)
            tier = await db.get_one(t.TierRow, user.tier_id)
            return UserProfile(language=user.language, tier=tier_limit(tier))

    async def list_users(
        self, *, query: str, limit: int, after: Keyset | None, now: datetime
    ) -> list[UserSummary]:
        user, account, telegram = t.UserRow, t.AuthAccountRow, t.TelegramIdentityRow
        blocked = exists().where(t.UserBlockRow.user_id == user.id, in_force(now))
        statement = (
            select(
                user.id,
                user.created_at,
                t.TierRow.code,
                blocked,
                account.email.is_not(None),
                telegram.telegram_id.is_not(None),
            )
            .join(t.TierRow, t.TierRow.id == user.tier_id)
            .outerjoin(account, account.user_id == user.id)
            .outerjoin(telegram, telegram.user_id == user.id)
            .order_by(user.created_at.desc(), user.id.desc())
            .limit(limit)
        )
        if after is not None:
            statement = statement.where(tuple_(user.created_at, user.id) < after)
        if query:
            statement = statement.where(
                or_(
                    *(
                        column.icontains(query, autoescape=True)
                        for column in (account.email, telegram.username, telegram.display_name)
                    )
                )
            )
        kinds = {(True, True): "both", (True, False): "email", (False, True): "telegram"}
        async with self._factory() as db:
            return [
                UserSummary(
                    user_id=user_id,
                    created_at=created_at,
                    tier_code=tier_code,
                    blocked=is_blocked,
                    account_kind=kinds.get((has_email, has_telegram), "none"),
                )
                for user_id, created_at, tier_code, is_blocked, has_email, has_telegram in (
                    await db.execute(statement)
                )
            ]

    async def details(self, user_id: UUID) -> UserDetails | None:
        async with self._factory() as db:
            row = (
                await db.execute(
                    select(t.UserRow, t.TierRow, t.AuthAccountRow, t.TelegramIdentityRow)
                    .join(t.TierRow, t.TierRow.id == t.UserRow.tier_id)
                    .outerjoin(t.AuthAccountRow, t.AuthAccountRow.user_id == t.UserRow.id)
                    .outerjoin(t.TelegramIdentityRow, t.TelegramIdentityRow.user_id == t.UserRow.id)
                    .where(t.UserRow.id == user_id)
                )
            ).one_or_none()
        if row is None:
            return None
        user, tier, account, telegram = row
        return UserDetails(
            user_id=user.id,
            created_at=user.created_at,
            language=user.language,
            tier=tier_limit(tier),
            email=account.email if account else None,
            email_verified=account is not None and account.verification_id is None,
            telegram=TelegramAccount.model_validate(telegram, from_attributes=True)
            if telegram
            else None,
        )

    async def set_language(self, user_id: UUID, language: str) -> None:
        async with self._factory.begin() as db:
            user = await db.get_one(t.UserRow, user_id)
            user.language = language


class PostgresCVRepository:
    def __init__(self, factory: Factory) -> None:
        self._factory = factory

    async def add(self, cv: CVRecord) -> None:
        async with self._factory.begin() as db:
            db.add(t.CVRow(**cv.model_dump()))

    async def get(self, user_id: UUID, cv_id: UUID) -> CVRecord | None:
        async with self._factory() as db:
            row = await _owned(db, t.CVRow, user_id, cv_id)
            return _cv(row) if row else None

    async def list_names(self, user_id: UUID) -> list[tuple[UUID, str, str]]:
        async with self._factory() as db:
            rows = await db.execute(
                select(t.CVRow.id, t.CVRow.filename, t.CVRow.title)
                .where(t.CVRow.user_id == user_id, t.CVRow.deleted_at.is_(None))
                .order_by(t.CVRow.created_at.desc(), t.CVRow.id)
            )
            return [(row.id, row.filename, row.title or row.filename) for row in rows]

    async def rename(self, user_id: UUID, cv_id: UUID, title: str) -> CVRecord | None:
        async with self._factory.begin() as db:
            row = await _owned(db, t.CVRow, user_id, cv_id, for_update=True)
            if row is None:
                return None
            row.title = title
            return _cv(row)

    async def update_tags(self, user_id: UUID, cv_id: UUID, tags: list[str]) -> CVRecord | None:
        async with self._factory.begin() as db:
            row = await _owned(db, t.CVRow, user_id, cv_id, for_update=True)
            if row is None:
                return None
            row.tags = tags
            return _cv(row)

    async def delete(self, user_id: UUID, cv_id: UUID) -> bool:
        async with self._factory.begin() as db:
            row = await _owned(db, t.CVRow, user_id, cv_id, for_update=True)
            if row is None:
                return False
            row.deleted_at = utc_now()
            return True

    async def update_parsed(
        self, user_id: UUID, cv_id: UUID, *, text: str | None, profile: dict[str, Any] | None
    ) -> CVRecord | None:
        async with self._factory.begin() as db:
            row = await _owned(db, t.CVRow, user_id, cv_id, for_update=True)
            if row is None:
                return None
            row.text, row.profile = text, profile
            return _cv(row)


class PostgresSessionRepository:
    def __init__(self, factory: Factory, clock: Callable[[], datetime] = utc_now) -> None:
        self._factory, self._clock = factory, clock

    async def create(
        self, user_id: UUID, config: SessionConfigSnapshot, cv_id: UUID | None = None
    ) -> SessionRecord:
        async with self._factory.begin() as db:
            await db.scalar(
                select(t.UserRow).where(t.UserRow.id == user_id).with_for_update(key_share=True)
            )
            now = self._clock()
            await ensure_not_blocked(db, user_id, now)
            if cv_id is not None and not await _owned(db, t.CVRow, user_id, cv_id, for_update=True):
                raise CVNotFoundError(str(cv_id))
            row = t.SessionRow(
                id=uuid.uuid4(),
                user_id=user_id,
                cv_id=cv_id,
                config=config.model_dump(mode="json"),
                status=SessionStatus.CREATED,
                created_at=now,
            )
            db.add(row)
            await db.flush()
            return _session(row)

    async def get(self, user_id: UUID, session_id: UUID) -> SessionRecord | None:
        async with self._factory() as db:
            row = await _owned(db, t.SessionRow, user_id, session_id)
            return _session(row) if row else None

    async def get_any(self, session_id: UUID) -> SessionRecord | None:
        async with self._factory() as db:
            row = await db.scalar(
                select(t.SessionRow).where(
                    t.SessionRow.id == session_id, t.SessionRow.deleted_at.is_(None)
                )
            )
            return _session(row) if row else None

    async def delete(self, user_id: UUID, session_id: UUID) -> bool:
        async with self._factory.begin() as db:
            row = await _owned(db, t.SessionRow, user_id, session_id, for_update=True)
            if row is None:
                return False
            if row.status == SessionStatus.ACTIVE:
                raise ValueError("Cannot delete an active interview")
            now = utc_now()
            row.deleted_at = now
            await db.execute(
                update(t.ReportRow)
                .where(
                    t.ReportRow.session_id == session_id,
                    t.ReportRow.user_id == user_id,
                    t.ReportRow.deleted_at.is_(None),
                )
                .values(deleted_at=now)
            )
            await _deactivate_jobs(db, user_id, session_id, now)
            return True

    async def list_for_quota(
        self, user_id: UUID, since: datetime, until: datetime
    ) -> list[SessionRecord]:
        async with self._factory() as db:
            rows = await db.scalars(
                select(t.SessionRow).where(
                    t.SessionRow.user_id == user_id,
                    t.SessionRow.reserved_at >= since,
                    t.SessionRow.reserved_at < until,
                )
            )
            return [_session(row) for row in rows]

    async def reserve(
        self, user_id: UUID, session_id: UUID, limit: TierLimit | None
    ) -> SessionRecord | None:
        async with self._factory.begin() as db:
            # key_share=True without read=True compiles to FOR NO KEY UPDATE.
            await db.scalar(
                select(t.UserRow).where(t.UserRow.id == user_id).with_for_update(key_share=True)
            )
            row = await _owned(db, t.SessionRow, user_id, session_id, for_update=True)
            if row is None:
                return None
            # Active: reconnecting to a running interview; closed: the service rejects it.
            if row.status != SessionStatus.CREATED:
                return _session(row)
            now = self._clock()
            await ensure_not_blocked(db, user_id, now)
            start, end = day_bounds(now)
            # A reservation from an earlier day is checked again, so it cannot be carried over.
            if (row.reserved_at is None or row.reserved_at < start) and limit is not None:
                rows = await db.scalars(
                    select(t.SessionRow).where(
                        t.SessionRow.user_id == user_id,
                        t.SessionRow.reserved_at >= start,
                        t.SessionRow.reserved_at < end,
                    )
                )
                check_duration(
                    snapshot(limit, [_session(r) for r in rows], now),
                    row.config["duration_min"],
                )
            # Every token moves the reservation forward: it never expires under a live token.
            row.reserved_at = now
            return _session(row)

    async def release_stale_reservations(self, reserved_before: datetime) -> int:
        async with self._factory.begin() as db:
            released = await db.scalars(
                update(t.SessionRow)
                .where(
                    t.SessionRow.status == SessionStatus.CREATED,
                    t.SessionRow.started_at.is_(None),
                    t.SessionRow.reserved_at < reserved_before,
                )
                .values(reserved_at=None)
                .returning(t.SessionRow.id)
            )
            return len(released.all())

    async def get_for_agent(self, session_id: UUID) -> SessionRecord | None:
        async with self._factory() as session:
            row = await session.get(t.SessionRow, session_id)
            return _session(row) if row and row.deleted_at is None else None

    async def list_recent(
        self, user_id: UUID, *, limit: int = 50, offset: int = 0
    ) -> list[SessionRecord]:
        async with self._factory() as db:
            rows = await db.scalars(
                select(t.SessionRow)
                .where(t.SessionRow.user_id == user_id, t.SessionRow.deleted_at.is_(None))
                .order_by(t.SessionRow.created_at.desc(), t.SessionRow.id)
                .limit(limit)
                .offset(offset)
            )
            return [_session(r) for r in rows]

    async def list_history(
        self, user_id: UUID, *, limit: int, before: UUID | None, search: str
    ) -> list[InterviewHistoryRecord]:
        session, report, version = t.SessionRow, t.ReportRow, t.ReportVersionRow
        latest = (
            select(
                version.body["language"].label("language"),
                version.body["technical"].label("technical"),
            )
            .where(
                version.report_id == report.id,
                version.user_id == user_id,
                report.status == ReportStatus.READY,
            )
            .order_by(version.version.desc())
            .limit(1)
            .correlate(report)
            .lateral()
        )
        query = (
            select(session, report.status, latest.c.language, latest.c.technical)
            .outerjoin(
                report,
                (report.session_id == session.id)
                & (report.user_id == user_id)
                & report.deleted_at.is_(None),
            )
            .outerjoin(latest, true())
            .where(
                session.user_id == user_id,
                session.deleted_at.is_(None),
                session.status.in_([SessionStatus.COMPLETED, SessionStatus.INTERRUPTED]),
                session.started_at.is_not(None),
            )
            .order_by(session.created_at.desc(), session.id.desc())
            .limit(limit)
        )
        if before is not None:
            cursor = aliased(t.SessionRow)
            marker = (
                select(cursor.created_at, cursor.id)
                .where(cursor.id == before, cursor.user_id == user_id)
                .scalar_subquery()
            )
            query = query.where(tuple_(session.created_at, session.id) < marker)

        for word in search.split():
            query = query.where(
                or_(
                    cast(session.config["scope"], String).icontains(word, autoescape=True),
                    session.config["title"].astext.icontains(word, autoescape=True),
                    session.config["tech_level"].astext.icontains(word, autoescape=True),
                    session.config["language_level"].astext.icontains(word, autoescape=True),
                    latest.c.language["cefr"].astext.icontains(word, autoescape=True),
                )
            )

        async with self._factory() as db:
            rows = await db.execute(query)
            return [
                InterviewHistoryRecord(
                    session=_session(row),
                    report_status=report_status,
                    assessment={"language": language, "technical": technical}
                    if isinstance(language, dict) and isinstance(technical, list)
                    else None,
                )
                for row, report_status, language, technical in rows
            ]

    async def list_by_status(
        self, status: SessionStatus, *, limit: int = 100
    ) -> list[SessionRecord]:
        async with self._factory() as db:
            rows = await db.scalars(
                select(t.SessionRow)
                .where(t.SessionRow.status == status, t.SessionRow.deleted_at.is_(None))
                .order_by(t.SessionRow.created_at, t.SessionRow.id)
                .limit(limit)
            )
            return [_session(r) for r in rows]

    async def set_status(
        self,
        user_id: UUID,
        session_id: UUID,
        status: SessionStatus,
        *,
        end_reason: str | None = None,
        ended_at: datetime | None = None,
    ) -> SessionRecord | None:
        async with self._factory.begin() as db:
            row = await _owned(db, t.SessionRow, user_id, session_id, for_update=True)
            if row is None:
                return None
            now = utc_now()
            row.status = status
            if status is SessionStatus.ACTIVE and row.started_at is None:
                row.started_at = now
                # A started interview is always counted, even if its reservation was released.
                row.reserved_at = row.reserved_at or now
            if status in (SessionStatus.COMPLETED, SessionStatus.INTERRUPTED):
                row.ended_at = ended_at if ended_at is not None else now
                row.end_reason = end_reason
            return _session(row)


class PostgresTurnRepository:
    def __init__(self, factory: Factory) -> None:
        self._factory = factory

    async def add(self, turn: TurnRecord) -> None:
        data = turn.model_dump(mode="json", exclude={"created_at"})
        data["id"], data["session_id"], data["user_id"] = turn.id, turn.session_id, turn.user_id
        try:
            async with self._factory.begin() as db:
                db.add(t.TurnRow(**data, created_at=turn.created_at))
        except IntegrityError as exc:
            if "uq_turn_session_id" in str(exc.orig):
                raise ValueError(
                    f"turn seq {turn.seq} already exists in {turn.session_id}"
                ) from exc
            raise

    async def list_for_session(self, user_id: UUID, session_id: UUID) -> list[TurnRecord]:
        async with self._factory() as db:
            rows = await db.scalars(
                select(t.TurnRow)
                .where(
                    t.TurnRow.user_id == user_id,
                    t.TurnRow.session_id == session_id,
                    _visible_session(user_id, session_id),
                )
                .order_by(t.TurnRow.seq)
            )
            return [_turn(r) for r in rows]


class PostgresReportRepository:
    def __init__(self, factory: Factory) -> None:
        self._factory = factory

    async def get_or_create(self, user_id: UUID, session_id: UUID) -> ReportRecord:
        async with self._factory.begin() as db:
            if not await _owned(db, t.SessionRow, user_id, session_id, for_update=True):
                raise KeyError(session_id)
            await db.execute(
                insert(t.ReportRow)
                .values(
                    id=uuid.uuid4(),
                    user_id=user_id,
                    session_id=session_id,
                    status=ReportStatus.PENDING,
                    partial=False,
                )
                .on_conflict_do_nothing(index_elements=["session_id"])
            )
            row = await _report_row(db, user_id, session_id)
            if row is None:
                raise KeyError(session_id)
            return _report(row)

    async def get(self, user_id: UUID, session_id: UUID) -> ReportRecord | None:
        async with self._factory() as db:
            row = await _report_row(db, user_id, session_id)
            return _report(row) if row else None

    async def delete(self, user_id: UUID, session_id: UUID) -> bool:
        async with self._factory.begin() as db:
            if not await _owned(db, t.SessionRow, user_id, session_id, for_update=True):
                return False
            row = await _report_row(db, user_id, session_id, for_update=True)
            if row is None:
                return False
            row.deleted_at = utc_now()
            await _deactivate_jobs(db, user_id, session_id, row.deleted_at)
            return True

    async def list_recent(
        self, user_id: UUID, *, limit: int = 50, offset: int = 0
    ) -> list[ReportRecord]:
        async with self._factory() as db:
            rows = await db.scalars(
                select(t.ReportRow)
                .where(
                    t.ReportRow.user_id == user_id,
                    t.ReportRow.deleted_at.is_(None),
                    _visible_session(user_id, t.ReportRow.session_id),
                )
                .order_by(t.ReportRow.created_at.desc(), t.ReportRow.id)
                .limit(limit)
                .offset(offset)
            )
            return [_report(r) for r in rows]

    async def set_status(
        self, user_id: UUID, session_id: UUID, status: ReportStatus, *, partial: bool | None = None
    ) -> ReportRecord | None:
        async with self._factory.begin() as db:
            row = await _report_row(db, user_id, session_id, for_update=True)
            if row is None:
                return None
            row.status = status
            if partial is not None:
                row.partial = partial
            await db.flush()
            await db.refresh(row)
            return _report(row)

    async def add_version(
        self,
        user_id: UUID,
        session_id: UUID,
        *,
        prompt_version: str,
        model: str,
        body: dict[str, Any],
    ) -> ReportVersionRecord:
        async with self._factory.begin() as db:
            report = await _report_row(db, user_id, session_id, for_update=True)
            if report is None:
                raise KeyError(session_id)
            last = await db.scalar(
                select(func.max(t.ReportVersionRow.version)).where(
                    t.ReportVersionRow.report_id == report.id
                )
            )
            row = t.ReportVersionRow(
                id=uuid.uuid4(),
                report_id=report.id,
                user_id=user_id,
                version=(last or 0) + 1,
                prompt_version=prompt_version,
                model=model,
                body=body,
                created_at=utc_now(),
            )
            db.add(row)
            await db.flush()
            return _report_version(row)

    async def latest_version(self, user_id: UUID, session_id: UUID) -> ReportVersionRecord | None:
        async with self._factory() as db:
            row = await db.scalar(
                select(t.ReportVersionRow)
                .join(t.ReportRow, t.ReportRow.id == t.ReportVersionRow.report_id)
                .where(
                    t.ReportRow.user_id == user_id,
                    t.ReportRow.session_id == session_id,
                    t.ReportRow.deleted_at.is_(None),
                    _visible_session(user_id, session_id),
                )
                .order_by(t.ReportVersionRow.version.desc())
                .limit(1)
            )
            return _report_version(row) if row else None

    async def versions(self, user_id: UUID, session_id: UUID) -> list[ReportVersionRecord]:
        async with self._factory() as db:
            rows = await db.scalars(
                select(t.ReportVersionRow)
                .join(t.ReportRow, t.ReportRow.id == t.ReportVersionRow.report_id)
                .where(
                    t.ReportRow.user_id == user_id,
                    t.ReportRow.session_id == session_id,
                    t.ReportRow.deleted_at.is_(None),
                    _visible_session(user_id, session_id),
                )
                .order_by(t.ReportVersionRow.version)
            )
            return [_report_version(r) for r in rows]


class PostgresLevelHistoryRepository:
    def __init__(self, factory: Factory) -> None:
        self._factory = factory

    async def add_many(self, entries: Sequence[LevelHistoryRecord]) -> None:
        async with self._factory.begin() as db:
            db.add_all(t.LevelHistoryRow(**e.model_dump()) for e in entries)

    async def replace_for_session(
        self, user_id: UUID, session_id: UUID, entries: Sequence[LevelHistoryRecord]
    ) -> None:
        async with self._factory.begin() as db:
            if await _report_row(db, user_id, session_id, for_update=True) is None:
                return
            await db.execute(
                delete(t.LevelHistoryRow).where(
                    t.LevelHistoryRow.user_id == user_id,
                    t.LevelHistoryRow.session_id == session_id,
                )
            )
            db.add_all(t.LevelHistoryRow(**e.model_dump()) for e in entries)

    async def list_for_user(
        self, user_id: UUID, *, kind: str | None = None, since: datetime | None = None
    ) -> list[LevelHistoryRecord]:
        stmt = select(t.LevelHistoryRow).where(
            t.LevelHistoryRow.user_id == user_id,
            _visible_session(user_id, t.LevelHistoryRow.session_id),
            ~select(t.ReportRow.id)
            .where(
                t.ReportRow.session_id == t.LevelHistoryRow.session_id,
                t.ReportRow.user_id == user_id,
                t.ReportRow.deleted_at.is_not(None),
            )
            .exists(),
        )
        if kind is not None:
            stmt = stmt.where(t.LevelHistoryRow.kind == kind)
        if since is not None:
            stmt = stmt.where(t.LevelHistoryRow.recorded_at >= since)
        async with self._factory() as db:
            rows = await db.scalars(
                stmt.order_by(t.LevelHistoryRow.recorded_at, t.LevelHistoryRow.id)
            )
            return [LevelHistoryRecord.model_validate(r, from_attributes=True) for r in rows]


# --- helpers ----------------------------------------------------------------


def _visible_session(user_id: UUID, session_id: UUID | SQLColumnExpression[UUID]) -> Exists:
    return (
        select(t.SessionRow.id)
        .where(
            t.SessionRow.id == session_id,
            t.SessionRow.user_id == user_id,
            t.SessionRow.deleted_at.is_(None),
        )
        .exists()
    )


async def _deactivate_jobs(
    db: AsyncSession, user_id: UUID, session_id: UUID, deleted_at: datetime
) -> None:
    await db.execute(
        update(t.JobRow)
        .where(
            t.JobRow.user_id == user_id,
            t.JobRow.payload["session_id"].astext == str(session_id),
            t.JobRow.deleted_at.is_(None),
        )
        .values(deleted_at=deleted_at)
    )


async def _owned[R: t.Base](
    db: AsyncSession, model: type[R], user_id: UUID, row_id: UUID, *, for_update: bool = False
) -> R | None:
    stmt = select(model).where(model.id == row_id, model.user_id == user_id)  # type: ignore[attr-defined]
    if model in (t.CVRow, t.SessionRow):
        stmt = stmt.where(model.deleted_at.is_(None))  # type: ignore[attr-defined]
    if for_update:
        stmt = stmt.with_for_update()
    return await db.scalar(stmt)


async def _report_row(
    db: AsyncSession, user_id: UUID, session_id: UUID, *, for_update: bool = False
) -> t.ReportRow | None:
    stmt = select(t.ReportRow).where(
        t.ReportRow.session_id == session_id,
        t.ReportRow.user_id == user_id,
        t.ReportRow.deleted_at.is_(None),
        _visible_session(user_id, session_id),
    )
    if for_update:
        stmt = stmt.with_for_update()
    return await db.scalar(stmt)


def tier_limit(r: t.TierRow) -> TierLimit:
    return TierLimit(
        code=r.code,
        name=r.name,
        daily_minutes=r.daily_minutes,
        max_session_minutes=r.max_session_minutes,
    )


def _cv(r: t.CVRow) -> CVRecord:
    return CVRecord.model_validate(r, from_attributes=True)


def _session(r: t.SessionRow) -> SessionRecord:
    return SessionRecord.model_validate(r, from_attributes=True)


def _turn(r: t.TurnRow) -> TurnRecord:
    return TurnRecord.model_validate(r, from_attributes=True).model_copy(
        update={"words": [Word.model_validate(w) for w in r.words]}
    )


def _report(r: t.ReportRow) -> ReportRecord:
    return ReportRecord.model_validate(r, from_attributes=True)


def _report_version(r: t.ReportVersionRow) -> ReportVersionRecord:
    return ReportVersionRecord.model_validate(r, from_attributes=True)
