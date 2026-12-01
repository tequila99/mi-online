from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from mockint.api.deps import Services
from mockint.api.rate_limit import FixedWindowLimiter
from mockint.api.routes import auth, cv, health, me, reports, sessions, telegram_auth


def build_app(services: Services, *, version: str) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # Rows reference user.id; the single MVP owner must exist before the first request.
        await services.users.ensure(services.user_id)
        yield

    app = FastAPI(
        title="mockint",
        lifespan=lifespan,
        version=version,
        # One schema per model in OpenAPI, no "-Input"/"-Output" duplicates.
        separate_input_output_schemas=False,
    )
    # X-Mockint-Token skips Origin checks: do not enable CORS without revisiting CSRF.
    app.state.rate_limiters = {
        bucket: FixedWindowLimiter(getattr(services, f"rate_limit_{bucket}"))
        for bucket in ("tg_login_ip", "tg_login_user", "ticket_issue", "ticket_redeem")
    }
    app.state.services = services
    app.state.version = version
    app.include_router(health.router, prefix="/api")
    for router in (
        auth.router,
        telegram_auth.router,
        me.router,
        sessions.router,
        cv.router,
        reports.router,
    ):
        app.include_router(router, prefix="/api")
    return app
