from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url


# Get project root directory (parent of backend)
PROJECT_ROOT = Path(__file__).parent.parent.parent.resolve()

class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    DATA_ROOT: Path = PROJECT_ROOT / "data" / "entities"
    DATABASE_URL: str = f"sqlite+aiosqlite:///{PROJECT_ROOT / 'data' / 'vc_portfolio.db'}"

    # Azure OpenAI deployments and reasoning effort by workload tier.
    AZURE_OPENAI_ENDPOINT: str = ""
    AZURE_OPENAI_API_KEY: str = ""
    AZURE_OPENAI_REASONING_DEPLOYMENT: str = "gpt-6.1-terra"
    AZURE_OPENAI_FAST_DEPLOYMENT: str = "gpt-6-luna"
    AZURE_OPENAI_REASONING_EFFORT: Literal["none", "minimal", "low", "medium", "high", "xhigh"] = "medium"
    AZURE_OPENAI_FAST_EFFORT: Literal["none", "minimal", "low", "medium", "high", "xhigh"] = "low"

    # Transcription uses its own deployment-scoped resource and Entra identity.
    AZURE_OPENAI_AUDIO_ENDPOINT: str = ""
    AZURE_OPENAI_AUDIO_DEPLOYMENT: str = "gpt-4o-transcribe"

    # ── Chat: shared settings ──
    CHAT_MAX_HISTORY_MESSAGES: int = 40
    CHAT_ENABLE_WEB_SEARCH: bool = True

    # ── Chat: mode selection ──
    # One-shot and workspace-agent chat modes.
    CHAT_DEFAULT_AGENT_MODE: str = "one_shot"

    # ── Chat: one-shot-only limits ──
    # These apply ONLY to one_shot mode. Agent mode has no attachment limits.
    CHAT_MAX_ATTACHMENT_BYTES: int = 20 * 1024 * 1024  # 20 MB per file
    # File count + text-char limits are hardcoded in chat_context.py:
    #   MAX_ATTACHMENTS = 10, MAX_TEXT_CHARS = 200_000

    # ── Chat: agent-only settings ──
    CHAT_AGENT_RECURSION_LIMIT: int = 100      # LangGraph recursion limit (workspace agent only)

    # Responses API stored response retention (0 disables chaining)
    AZURE_OPENAI_RESPONSE_TTL_DAYS: int = 30

    # Workspace
    WORKSPACE_MAX_FILE_BYTES: int = 1024 * 1024 * 1024
    WORKSPACE_MAX_ZIP_BYTES: int = 1024 * 1024 * 1024        # 1 GB per zip upload
    WORKSPACE_VERSION_RETENTION_DAYS: int = 30
    WORKSPACE_INTAKE_SAMPLE_SIZE: int = 5                   # Path B needs_sampling budget
    # Portfolio settings — fund registry for our positions
    FUNDS_CONFIG_PATH: Path = PROJECT_ROOT / "data" / "config" / "funds.json"

    # Portfolio — legal-review preset
    # Tier R1: raw template corpus shipped with the codebase (YC SAFE, NVCA, etc.)
    LEGAL_TEMPLATES_DIR: Path = PROJECT_ROOT / "backend" / "app" / "legal_templates"
    LEGAL_TEMPLATES_CONFIG_PATH: Path = PROJECT_ROOT / "data" / "config" / "legal_templates.json"
    # Tier R2: distilled review checklist (user-tunable rubric)
    LEGAL_REVIEW_CHECKLIST_CONFIG_PATH: Path = PROJECT_ROOT / "data" / "config" / "legal_review_checklist.json"

    # Academic Tracking v2 — separate DB + document-oriented storage
    ACADEMIC_DATABASE_URL: str = f"sqlite+aiosqlite:///{PROJECT_ROOT / 'data' / 'academic.db'}"
    ACADEMIC_SCHOLARS_DIR: Path = PROJECT_ROOT / "data" / "scholars"
    ACADEMIC_CONFIG_DIR: Path = PROJECT_ROOT / "data" / "config"
    SERPAPI_KEY: str = ""
    SEMANTIC_SCHOLAR_API_KEY: str = ""  # optional; free tier works without key

    # Disable scheduled work in staging while keeping manual workflows available.
    SCHEDULERS_ENABLED: bool = True

    # Shared-password gate for the SPA. Empty = no gate (local dev default).
    # When set, every request (except "/" and "/health") must carry an
    # X-Access-Password header matching this value. See middleware in main.py.
    APP_PASSWORD: str = ""

    # LangSmith tracing (project-level runtime config).
    LANGSMITH_TRACING: bool = False
    LANGSMITH_API_KEY: str = ""
    LANGSMITH_PROJECT: str = "vc-portfolio-agent"
    LANGSMITH_ENDPOINT: str = "https://api.smith.langchain.com"

    # CORS — comma-separated list of allowed origins, or "*" for any (dev default).
    # In production, set to the deployed frontend URL(s), e.g. the Firebase
    # Hosting domain. Multiple origins accepted comma-separated.
    CORS_ORIGINS: str = "*"

    @property
    def cors_origins_list(self) -> list[str]:
        raw = self.CORS_ORIGINS.strip()
        if not raw or raw == "*":
            return ["*"]
        return [o.strip() for o in raw.split(",") if o.strip()]

    @staticmethod
    def _database_url(raw: str, *, async_driver: bool) -> str:
        """Render a shared DB setting for the driver's TLS parameter."""
        url = make_url(raw)
        if url.get_backend_name() in {"postgresql", "postgres"}:
            driver = "postgresql+asyncpg" if async_driver else "postgresql+psycopg"
            tls_param = "ssl" if async_driver else "sslmode"
            alternate_tls_param = "sslmode" if async_driver else "ssl"
            query = dict(url.query)
            alternate = query.pop(alternate_tls_param, None)
            if alternate is not None:
                query.setdefault(tls_param, alternate)
            return url.set(drivername=driver, query=query).render_as_string(
                hide_password=False
            )
        if not async_driver and url.drivername == "sqlite+aiosqlite":
            return raw.replace("sqlite+aiosqlite:", "sqlite:", 1)
        return raw

    @property
    def database_url_async(self) -> str:
        return self._database_url(self.DATABASE_URL, async_driver=True)

    @property
    def database_url_sync(self) -> str:
        return self._database_url(self.DATABASE_URL, async_driver=False)

    @property
    def academic_database_url_async(self) -> str:
        return self._database_url(self.ACADEMIC_DATABASE_URL, async_driver=True)

    @property
    def academic_database_url_sync(self) -> str:
        return self._database_url(self.ACADEMIC_DATABASE_URL, async_driver=False)

    @staticmethod
    def _is_sqlite_url(url: str) -> bool:
        return url.startswith("sqlite")

    @property
    def portfolio_is_sqlite(self) -> bool:
        return self._is_sqlite_url(self.DATABASE_URL)

    @property
    def academic_is_sqlite(self) -> bool:
        return self._is_sqlite_url(self.ACADEMIC_DATABASE_URL)


settings = Settings()
