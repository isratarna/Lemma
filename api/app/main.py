"""FastAPI application factory. Run with ``uvicorn app.main:app --reload``."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError

from app import schemas
from app.ai.base import SpendCapExceeded
from app.auth import router as auth
from app.config import Settings, get_settings
from app.db import make_engine, make_sessionmaker
from app.deps import ensure_dev_user
from app.jobs import handlers as _job_handlers  # noqa: F401 - registers job handlers
from app.papers.verifying import assert_safe_verifier_sandbox
from app.rate_limit import IPRateLimiter
from app.routers import (
    courses,
    documents,
    explanations,
    ingest,
    notecheck,
    notes,
    papers,
    quiz,
    study,
    study_notes,
)
from app.services import build_services
from app.storage_supabase import make_storage

log = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        assert_safe_verifier_sandbox(settings)
        engine = make_engine(settings.database_url)
        app.state.engine = engine
        app.state.sessionmaker = make_sessionmaker(engine)
        # Shared with job handlers (LLM, embedder, vector index); tests may swap parts.
        app.state.services = build_services(
            settings, engine, app.state.sessionmaker, app.state.storage
        )
        try:
            with app.state.sessionmaker() as session:
                ensure_dev_user(session, settings.dev_user_email)
        except OperationalError:
            log.error("Database not initialised. Run `alembic upgrade head` in api/ first.")
            raise
        yield
        engine.dispose()

    app = FastAPI(
        title="Lemma API",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.storage = make_storage(settings)
    app.state.ai_rate_limiter = IPRateLimiter()

    @app.exception_handler(SpendCapExceeded)
    def _spend_cap_handler(_request: Request, exc: SpendCapExceeded) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content={"detail": str(exc)},
        )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        # pdf.js range loading reads the first three cross-origin; downloads read the
        # filename from Content-Disposition.
        expose_headers=["Content-Range", "Accept-Ranges", "Content-Length", "Content-Disposition"],
    )

    @app.get("/health", tags=["meta"])
    def health() -> schemas.Health:
        return schemas.Health(status="ok")

    # Body-size caps are set per router (not app-wide) so they run inside CORSMiddleware
    # and a 413 still carries CORS headers. The upload route sets its own larger limit.
    body_cap = settings.max_json_body_bytes
    app.include_router(courses.router, max_body_size=body_cap)
    app.include_router(documents.make_router(settings), max_body_size=body_cap)
    app.include_router(notes.router, max_body_size=body_cap)
    app.include_router(ingest.router, max_body_size=body_cap)
    app.include_router(study_notes.router, max_body_size=body_cap)
    app.include_router(explanations.router, max_body_size=body_cap)
    app.include_router(auth.router, max_body_size=body_cap)
    app.include_router(papers.router, max_body_size=body_cap)
    app.include_router(quiz.router, max_body_size=body_cap)
    app.include_router(study.router, max_body_size=body_cap)
    app.include_router(notecheck.router, max_body_size=body_cap)
    return app


app = create_app()
