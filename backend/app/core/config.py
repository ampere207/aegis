import logging
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

_DEV_FALLBACK_SECRET = "aegis-dev-secret-change-me"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", case_sensitive=True, extra="ignore")

    APP_NAME: str = "aegis-backend"
    APP_ENV: str = "development"  # development | production

    # --- Datastores -------------------------------------------------------
    DATABASE_URL: str
    REDIS_URL: str | None = "redis://localhost:6379/0"
    NEO4J_URI: str | None = None
    NEO4J_USER: str | None = None
    NEO4J_PASSWORD: str | None = None
    QDRANT_URL: str | None = None

    # --- AI ---------------------------------------------------------------
    GEMINI_API_KEY: str | None = None
    GEMINI_MODEL: str = "gemini-2.5-flash"
    GEMINI_EMBEDDING_MODEL: str = "models/text-embedding-004"
    LLM_CONTEXT_CHARS: int = 60_000
    LLM_MAX_RETRIES: int = 1

    # --- GitHub OAuth -------------------------------------------------------
    GITHUB_CLIENT_ID: str | None = None
    GITHUB_CLIENT_SECRET: str | None = None
    OAUTH_REDIRECT_URI: str | None = None  # defaults to {BACKEND_ORIGIN}/api/auth/callback

    # --- Web / security -----------------------------------------------------
    FRONTEND_ORIGIN: str = "http://localhost:3000"
    BACKEND_ORIGIN: str = "http://localhost:8000"
    ALLOWED_HOSTS: str = "localhost,127.0.0.1,backend,0.0.0.0"
    SECRET_KEY: str | None = None
    TOKEN_ENCRYPTION_KEY: str | None = None
    COOKIE_SECURE: bool | None = None  # None = secure only in production
    SESSION_TTL_SECONDS: int = 60 * 60 * 24 * 7

    # --- Ingestion ----------------------------------------------------------
    REPOS_STORAGE_PATH: str = "/repos_storage"
    MAX_REPO_SIZE_MB: int = 500
    MAX_FILE_BYTES: int = 512 * 1024
    MAX_FILES: int = 5000
    CLONE_TIMEOUT_SECONDS: int = 300

    # --- Worker -------------------------------------------------------------
    EMBEDDED_WORKER: bool = True
    WORKER_POLL_SECONDS: float = 2.0
    WORKER_CONCURRENCY: int = 1
    JOB_MAX_ATTEMPTS: int = 3
    JOB_STALE_SECONDS: int = 180

    @property
    def is_production(self) -> bool:
        return self.APP_ENV.lower() in {"prod", "production"}

    @property
    def cookie_secure(self) -> bool:
        return self.is_production if self.COOKIE_SECURE is None else self.COOKIE_SECURE

    @property
    def secret_key(self) -> str:
        """Key used to sign session JWTs. Required in production."""
        if self.SECRET_KEY:
            return self.SECRET_KEY
        # Development fallback keeps sessions issued by earlier versions valid.
        return self.GITHUB_CLIENT_SECRET or _DEV_FALLBACK_SECRET

    @property
    def oauth_redirect_uri(self) -> str:
        return self.OAUTH_REDIRECT_URI or f"{self.BACKEND_ORIGIN.rstrip('/')}/api/auth/callback"

    @property
    def allowed_hosts(self) -> list[str]:
        return [h.strip() for h in self.ALLOWED_HOSTS.split(",") if h.strip()]

    @property
    def allowed_origins(self) -> list[str]:
        return [o.rstrip("/") for o in {self.FRONTEND_ORIGIN, self.BACKEND_ORIGIN}]

    def validate_runtime(self) -> None:
        """Fail fast on insecure production configuration; warn in development."""
        if self.is_production:
            if not self.SECRET_KEY or len(self.SECRET_KEY) < 32:
                raise RuntimeError("SECRET_KEY must be set to a random value of at least 32 characters in production")
            if "*" in self.allowed_hosts:
                raise RuntimeError("ALLOWED_HOSTS must not contain '*' in production")
        elif not self.SECRET_KEY:
            logger.warning("SECRET_KEY is not set; using a development fallback. Set SECRET_KEY before deploying.")


settings = Settings()
