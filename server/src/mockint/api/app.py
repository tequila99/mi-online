from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager

from fastapi import FastAPI
from starlette.routing import BaseRoute

from mockint.api.deps import Services
from mockint.api.rate_limit import FixedWindowLimiter
from mockint.api.routes import auth, cv, health, me, reports, sessions, telegram_auth, tokens


def build_app(
    services: Services,
    *,
    version: str,
    extra_routes: tuple[BaseRoute, ...] = (),
    lifespan_hooks: tuple[Callable[[], AbstractAsyncContextManager[None]], ...] = (),
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # Rows reference user.id; the single MVP owner must exist before the first request.
        await services.users.ensure(services.user_id)
        async with AsyncExitStack() as stack:
            for hook in lifespan_hooks:
                await stack.enter_async_context(hook())
            yield

    app = FastAPI(
        title="mockint",
        lifespan=lifespan,
        version=version,
        # One schema per model in OpenAPI, no "-Input"/"-Output" duplicates.
        separate_input_output_schemas=False,
    )
    # X-Mockint-Token skips Origin checks: do not enable CORS without revisiting CSRF.
    app.router.routes.extend(extra_routes)
    app.state.rate_limiters = {
        bucket: FixedWindowLimiter(getattr(services, f"rate_limit_{bucket}"))
        for bucket in ("tg_login_ip", "tg_login_user", "ticket_issue", "ticket_redeem", "pat_issue")
    }
    app.state.services = services
    app.state.version = version
    app.include_router(health.router, prefix="/api")
    for router in (
        auth.router,
        telegram_auth.router,
        me.router,
        tokens.router,
        sessions.router,
        cv.router,
        reports.router,
    ):
        app.include_router(router, prefix="/api")
    return app
