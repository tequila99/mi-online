from fastapi import FastAPI

from mockint.api.deps import Services
from mockint.api.routes import health, stubs


def build_app(services: Services, *, version: str) -> FastAPI:
    app = FastAPI(
        title="mockint",
        version=version,
        # One schema per model in OpenAPI, no "-Input"/"-Output" duplicates.
        separate_input_output_schemas=False,
    )
    app.state.services = services
    app.state.version = version
    app.include_router(health.router, prefix="/api")
    app.include_router(stubs.router, prefix="/api")
    return app
