from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.errors import install_error_handlers
from app.api.middleware import (
    BodySizeLimitMiddleware,
    RateLimitMiddleware,
    RequestObservabilityMiddleware,
)
from app.api.v1 import api_v1
from app.logging_config import configure_logging
from app.observability import start_run
from app.settings import get_settings


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    configure_logging(settings)
    start_run(settings)
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title="Local Desktop Assistant",
        version="0.5.0",
        lifespan=lifespan,
    )
    install_error_handlers(app)
    app.add_middleware(RequestObservabilityMiddleware)
    app.add_middleware(BodySizeLimitMiddleware)
    app.add_middleware(RateLimitMiddleware)
    app.include_router(api_v1)
    return app


app = create_app()
