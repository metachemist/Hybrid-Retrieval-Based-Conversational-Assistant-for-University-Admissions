"""
Configuration settings for the admission chatbot backend.
Loads environment variables and provides type-safe configuration.
"""

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Placeholder values shipped in .env.example. The app refuses to start with any
# of these still in place unless DEBUG is on, so a misconfigured production
# deploy fails loudly instead of signing tokens with a public key.
INSECURE_DEFAULTS = {
    "SECRET_KEY": {"change-me-in-production", ""},
    "ADMIN_REGISTRATION_KEY": {"set-a-strong-secret-in-env", "your-strong-admin-key", ""},
}


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    # Application
    APP_NAME: str = "Rehnuma"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = False

    # Database
    DATABASE_URL: str = "postgresql://user:password@localhost:5432/admission_db"

    # Embeddings — Google gemini-embedding-001 at 768 dimensions. Output dims
    # below the native 3072 come back un-normalised, so the embedding layer
    # L2-normalises them (cosine == dot product for the HNSW index). Keep
    # EMBEDDING_DIMENSION in sync with app.models and the alembic migrations.
    EMBEDDING_MODEL: str = "gemini-embedding-001"
    EMBEDDING_DIMENSION: int = 768

    # LLM Providers. GEMINI_API_KEY drives both retrieval embeddings and answer
    # generation. OPENAI_API_KEY is optional — set it only to keep OpenAI as a
    # generation fallback.
    OPENAI_API_KEY: str | None = None
    GEMINI_API_KEY: str | None = None

    # LLM Settings
    LLM_TEMPERATURE: float = 0.3
    LLM_MAX_TOKENS: int = 1024
    # OpenAI model for the optional generation fallback (unused when
    # OPENAI_API_KEY is empty).
    OPENAI_MODEL: str = "gpt-4o"
    # Gemini model id for the primary generation provider. Kept in env because
    # Google rotates these faster than we redeploy; set it to whatever is current.
    GEMINI_MODEL: str = "gemini-3.6-flash"
    # Secondary Gemini model, tried only after the primary GEMINI_MODEL has
    # errored or returned nothing on a request. It sits in a separate quota
    # bucket and behind its own circuit breaker, so a blip on the primary model
    # no longer takes generation fully offline (OpenAI is usually not
    # configured). Set to "" to disable; keep it on a currently available model
    # (gemini-2.0-flash was retired by Google and now returns 404).
    GEMINI_FALLBACK_MODEL: str = "gemini-2.5-flash"
    # Per-call retry budget for a single Gemini model on transient failures
    # (429 / 5xx / network blip). 1 disables retries.
    GEMINI_MAX_ATTEMPTS: int = 3
    # Longest a model may take, retries included, before the next one is tried.
    # Streaming counts up to the first text; a whole answer is one deadline.
    # Whole answers take ~4 s (39 of 40 on the primary were within 8 s), but
    # a stalled call used to hold the user for the SDK's full 60 s, per model.
    # The last model gets longer, since nothing is left to fall back to.
    LLM_FIRST_TEXT_TIMEOUT: float = 8.0
    LLM_FIRST_TEXT_TIMEOUT_LAST: float = 20.0
    LLM_ANSWER_TIMEOUT: float = 30.0
    LLM_ANSWER_TIMEOUT_LAST: float = 45.0
    # Longest silence tolerated mid-answer before it is reported as cut off.
    LLM_STREAM_IDLE_TIMEOUT: float = 20.0

    # Where uploaded source PDFs are written. Relative paths resolve against the
    # process working directory. NOTE: on an ephemeral filesystem (e.g. Render's
    # free tier) anything written here is lost on redeploy, which breaks
    # /documents/{id}/reindex — point this at a mounted disk or object storage
    # for durable uploads.
    UPLOAD_DIR: str = "data/raw"

    # Wake the database and open the Gemini clients in the background at
    # startup (see app/__init__.py), so the first user does not pay ~7 s of
    # one-off setup. Costs one embedding call per process start.
    WARMUP_ON_STARTUP: bool = True

    # Retrieval Settings
    RETRIEVAL_TOP_K: int = 20
    RRF_K: int = 60
    RRF_WEIGHT_KEYWORD: float = 0.5
    RRF_WEIGHT_SEMANTIC: float = 0.5

    # Caching
    # Shared cache. Without a reachable Redis, answers are cached in process
    # memory instead (see app/core/cache.py).
    REDIS_URL: str | None = "redis://localhost:6379"
    CACHE_TTL_SECONDS: int = 86400  # 24 hours

    # Rate Limiting
    RATE_LIMIT_PER_MINUTE: int = 10
    RATE_LIMIT_PER_HOUR: int = 100

    # Auth
    SECRET_KEY: str = "change-me-in-production"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440  # 24 hours
    ADMIN_REGISTRATION_KEY: str = "set-a-strong-secret-in-env"

    # Password reset
    FRONTEND_URL: str = "http://localhost:3000"
    SMTP_HOST: str | None = None
    SMTP_PORT: int = 587
    SMTP_USER: str | None = None
    SMTP_PASSWORD: str | None = None
    SMTP_FROM: str | None = None

    # Monitoring
    SENTRY_DSN: str | None = None

    # CORS
    CORS_ORIGINS: list = ["http://localhost:3000", "http://localhost:8080"]

    model_config = SettingsConfigDict(
        env_file=".env",
        case_sensitive=True,
        extra="ignore",
    )

    @model_validator(mode="after")
    def _reject_insecure_defaults(self) -> "Settings":
        if self.DEBUG:
            return self
        offenders = [
            name
            for name, bad_values in INSECURE_DEFAULTS.items()
            if getattr(self, name) in bad_values
        ]
        if offenders:
            raise ValueError(
                "Refusing to start with placeholder secrets: "
                + ", ".join(offenders)
                + ". Set them in the environment, or set DEBUG=true for local use."
            )
        return self


# Global settings instance
settings = Settings()
