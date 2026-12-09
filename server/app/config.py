from functools import lru_cache

from pydantic import AwareDatetime
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration, loaded from environment variables / .env."""

    model_config = SettingsConfigDict(env_file=".env", env_prefix="", extra="ignore")

    app_name: str = "Agent Tracer"
    environment: str = "development"  # development | production | test
    log_level: str = "INFO"
    public_api_docs: bool = False
    trace_retention_enabled_at: AwareDatetime | None = None
    openai_provider_hosts: str = ""
    anthropic_provider_hosts: str = ""
    gemini_provider_hosts: str = ""

    database_url: str = "postgresql+asyncpg://tracer:tracer@localhost:5432/agent_tracer"
    # Secret used to derive the credential-encryption key.
    # MUST be overridden in production (>= 32 chars).
    secret_key: str = "dev-only-secret-change-me"
    # Optional previous secret key for seamless MultiFernet credential rotation.
    secret_key_previous: str | None = None

    # Comma-separated list of allowed CORS origins for the SPA dev server.
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Optional "Sign in with Google" OAuth 2.0 (OIDC) settings.
    google_oauth_client_id: str | None = None
    google_oauth_client_secret: str | None = None
    # Optional explicit callback URI (e.g. https://agent-tracer.ericzwierzynski.dev/api/auth/google/callback).
    # When unset, derived from the request origin if it appears in CORS_ORIGINS.
    google_oauth_redirect_uri: str | None = None

    # Ingest guardrails
    max_ingest_body_bytes: int = 10 * 1024 * 1024  # 10 MiB
    max_spans_per_batch: int = 1000
    ingest_rate_limit_batches: int = 120
    ingest_rate_limit_window_seconds: int = 60

    # Auth & public endpoint rate limiting (per IP)
    auth_client_ip_header: str | None = None
    auth_trusted_proxy_secret: str | None = None
    auth_rate_limit_attempts: int = 20
    auth_rate_limit_window_seconds: int = 60
    share_rate_limit_requests: int = 60
    share_rate_limit_window_seconds: int = 60

    # Live SSE concurrency cap per authenticated user
    max_sse_streams_per_user: int = 20

    # Background jobs: "inline" runs the worker inside the API process,
    # "external" expects `python -m app.worker`, "off" disables it.
    worker_mode: str = "inline"
    worker_concurrency: int = 2

    # Model used by LLM-judge evaluators unless an evaluator overrides it.
    default_judge_model: str = "claude-opus-5-5"
    # Model calls made in parallel by one experiment run.
    experiment_concurrency: int = 4

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def google_oauth_enabled(self) -> bool:
        return bool(
            (self.google_oauth_client_id or "").strip()
            and (self.google_oauth_client_secret or "").strip()
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
