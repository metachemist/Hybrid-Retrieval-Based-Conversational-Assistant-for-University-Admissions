"""
Rehnuma - University of Karachi admissions assistant, FastAPI Backend
"""
import asyncio
import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
import sentry_sdk
from .core.config import settings
from .core.ratelimit import limiter
from .api import chat, documents, health, auth, admin


logger = logging.getLogger(__name__)


def _warm_up() -> None:
    """Pay the first request's one-off costs at startup instead.

    Measured on the first query after a restart: ~4.8 s for Neon to wake and
    open a connection, ~2 s to import google-genai and open the embedding
    client's TLS connection, against ~1 s for a warm retrieval. Each step is
    best-effort - a failure here only means the first user pays that cost.
    """
    from sqlalchemy import text

    from .core.database import SessionLocal
    from .services.rag.llm_provider import get_llm_provider
    from .services.retrieval.embeddings import get_embedding_model

    def ping_db():
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))

    def open_llm_clients():
        for provider in get_llm_provider().providers:
            if provider.is_available and hasattr(provider, "_get_client"):
                provider._get_client()  # client setup only, no generation call

    steps = [
        ("database", ping_db),
        ("embedding", lambda: get_embedding_model().encode_query("warm up")),
        ("llm clients", open_llm_clients),
    ]
    timings = []
    for name, step in steps:
        t0 = time.monotonic()
        try:
            step()
            timings.append(f"{name} {time.monotonic() - t0:.1f}s")
        except Exception as e:  # noqa: BLE001 - warm-up must never take the app down
            timings.append(f"{name} FAILED")
            logger.warning("Warm-up: %s step failed: %s", name, e)
    logger.info("Warm-up finished: %s", ", ".join(timings))


@asynccontextmanager
async def _lifespan(app: FastAPI):
    # In the background, so startup (and the platform's health check) never
    # waits on it; a request that lands mid-warm-up just warms up itself.
    task = None
    if settings.WARMUP_ON_STARTUP:
        task = asyncio.create_task(asyncio.to_thread(_warm_up))
    yield
    if task is not None and not task.done():
        task.cancel()


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""

    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        description="Rehnuma: hybrid RAG-based conversational assistant for University of Karachi admission policies",
        lifespan=_lifespan,
    )

    # Rate limiting — the shared limiter is applied per-route via
    # @limiter.limit(...) decorators (see app/api/chat.py, app/api/auth.py).
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

    # Configure CORS
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Configure Sentry for error tracking
    if settings.SENTRY_DSN:
        sentry_sdk.init(
            dsn=settings.SENTRY_DSN,
            traces_sample_rate=0.1,
            profiles_sample_rate=0.1,
        )

    # Include routers
    app.include_router(auth.router, prefix="/api", tags=["auth"])
    app.include_router(admin.router, prefix="/api", tags=["admin"])
    app.include_router(chat.router, prefix="/api", tags=["chat"])
    app.include_router(documents.router, prefix="/api", tags=["documents"])
    app.include_router(health.router, prefix="/api", tags=["health"])
    
    @app.get("/")
    async def root():
        """Root endpoint."""
        return {
            "name": settings.APP_NAME,
            "version": settings.APP_VERSION,
            "status": "running"
        }
    
    return app


app = create_app()
