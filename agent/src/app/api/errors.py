from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.errors import AppError, ConflictError, MissingSecretError, NotFoundError, SettingsError
from app.llm.types import FallbackExhaustedError, ModelBlockedError, ProviderError
from app.services.files import PathNotAllowedError


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(NotFoundError)
    async def _not_found(_: Request, exc: NotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": exc.message})

    @app.exception_handler(ConflictError)
    async def _conflict(_: Request, exc: ConflictError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": exc.message})

    @app.exception_handler(PathNotAllowedError)
    async def _forbidden_path(_: Request, exc: PathNotAllowedError) -> JSONResponse:
        return JSONResponse(status_code=403, content={"detail": exc.message})

    @app.exception_handler(MissingSecretError)
    async def _missing_secret(_: Request, exc: MissingSecretError) -> JSONResponse:
        return JSONResponse(status_code=500, content={"detail": exc.message})

    @app.exception_handler(SettingsError)
    async def _settings(_: Request, exc: SettingsError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": exc.message})

    @app.exception_handler(ModelBlockedError)
    async def _model_blocked(_: Request, exc: ModelBlockedError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": exc.message})

    @app.exception_handler(FallbackExhaustedError)
    async def _exhausted(_: Request, exc: FallbackExhaustedError) -> JSONResponse:
        tried = [
            {"model": t.model_id, "attempt": t.attempt, "kind": t.error_kind} for t in exc.tried
        ]
        return JSONResponse(status_code=502, content={"detail": exc.message, "tried": tried})

    @app.exception_handler(ProviderError)
    async def _provider(_: Request, exc: ProviderError) -> JSONResponse:
        return JSONResponse(status_code=502, content={"detail": f"LLM provider error: {exc.kind}"})

    @app.exception_handler(AppError)
    async def _app(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": exc.message})
