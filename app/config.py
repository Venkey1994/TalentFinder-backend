"""
TalentFlow Configuration
All values should be set via environment variables (.env file)
No hardcoded secrets or URLs - use .env.example as reference
"""
from pydantic_settings import BaseSettings
from functools import lru_cache
from typing import Optional
from pathlib import Path
import os

# Get the directory where this config file is located
CONFIG_DIR = Path(__file__).resolve().parent
# The .env file should be in the parent directory (project root)
ENV_FILE_PATH = CONFIG_DIR.parent / ".env"
print(f"[CONFIG] Looking for .env at: {ENV_FILE_PATH}")
print(f"[CONFIG] .env exists: {ENV_FILE_PATH.exists()}")


class Settings(BaseSettings):
    # Application
    APP_NAME: str = "TalentFlow API"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = False
    ENVIRONMENT: str = "development"
    FRONTEND_URL: str = ""  # Required: Set in .env (e.g., "http://localhost:3000")
    BASE_DOMAIN: str = ""  # e.g. "0sms.com"
    APP_SUBDOMAIN: str = "app"  # subdomain prefix, e.g. "xmedia" → xmedia.0sms.com

    @property
    def CNAME_TARGET(self) -> str:
        """The hostname custom domains should CNAME to."""
        if self.BASE_DOMAIN:
            return f"{self.APP_SUBDOMAIN}.{self.BASE_DOMAIN}"
        # Fall back to FRONTEND_URL hostname
        if self.FRONTEND_URL:
            from urllib.parse import urlparse
            return urlparse(self.FRONTEND_URL).hostname or ""
        return ""

    # Startup options
    SKIP_TENANT_MIGRATIONS: bool = False  # Set to true to skip tenant schema migrations on startup
    SQL_ECHO: bool = False  # Set to true to echo all SQL queries (independent of DEBUG)

    # Database - ALL values MUST come from environment
    DATABASE_HOST: str = ""  # Required: Set in .env
    DATABASE_PORT: int = 5432
    DATABASE_NAME: str = ""  # Required: Set in .env (e.g., "landlord_stg")
    SHARED_DATABASE_NAME: str = ""  # Required: Set in .env (e.g., "talentflow_shared")
    DATABASE_USER: str = ""  # Required: Set in .env
    DATABASE_PASSWORD: str = ""  # Required: Set in .env

    @property
    def DATABASE_URL(self) -> str:
        if not all([self.DATABASE_HOST, self.DATABASE_NAME, self.DATABASE_USER, self.DATABASE_PASSWORD]):
            raise ValueError("Database configuration missing. Set DATABASE_HOST, DATABASE_NAME, DATABASE_USER, DATABASE_PASSWORD in .env")
        return f"postgresql+asyncpg://{self.DATABASE_USER}:{self.DATABASE_PASSWORD}@{self.DATABASE_HOST}:{self.DATABASE_PORT}/{self.DATABASE_NAME}"

    @property
    def DATABASE_URL_SYNC(self) -> str:
        if not all([self.DATABASE_HOST, self.DATABASE_NAME, self.DATABASE_USER, self.DATABASE_PASSWORD]):
            raise ValueError("Database configuration missing. Set DATABASE_HOST, DATABASE_NAME, DATABASE_USER, DATABASE_PASSWORD in .env")
        return f"postgresql://{self.DATABASE_USER}:{self.DATABASE_PASSWORD}@{self.DATABASE_HOST}:{self.DATABASE_PORT}/{self.DATABASE_NAME}"

    def get_tenant_database_url(self, database_name: str, sync: bool = False) -> str:
        """Build database URL for a specific tenant database"""
        if not all([self.DATABASE_HOST, self.DATABASE_USER, self.DATABASE_PASSWORD]):
            raise ValueError("Database configuration missing. Set DATABASE_HOST, DATABASE_USER, DATABASE_PASSWORD in .env")
        driver = "postgresql" if sync else "postgresql+asyncpg"
        return f"{driver}://{self.DATABASE_USER}:{self.DATABASE_PASSWORD}@{self.DATABASE_HOST}:{self.DATABASE_PORT}/{database_name}"

    # JWT Authentication - Secret MUST come from environment
    JWT_SECRET_KEY: str = ""  # Required: Set in .env (generate with: openssl rand -hex 32)
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 480  # 8 hours (increased from 1 hour)
    JWT_REFRESH_TOKEN_EXPIRE_DAYS: int = 30  # 30 days (increased from 7 days)

    # OpenAI / LLM
    OPENAI_API_KEY: Optional[str] = None  # Required for resume parsing/embeddings
    GEMINI_API_KEY: Optional[str] = None  # Required for AI Talent Match filtering
    EMBEDDING_MODEL: str = "text-embedding-3-large"
    LLM_MODEL: str = "gpt-4o-mini"

    # ── AI Interview Engine ──────────────────────────────────────
    AI_INTERVIEW_ENABLED: bool = True

    # LLM Provider & Models
    GROQ_API_KEY: Optional[str] = None
    AI_LLM_PROVIDER: str = "groq"                        # "groq" or "openai"
    AI_LLM_MODEL_GROQ: str = "llama-3.3-70b-versatile"
    AI_LLM_MODEL_OPENAI: str = "gpt-4o"
    AI_LLM_MAX_TOKENS: int = 300
    AI_LLM_TEMPERATURE: float = 0.7

    # ASR (Speech-to-Text)
    AI_ASR_MODEL: str = ""
    AI_ASR_SAMPLE_RATE: int = 16000                       # Hz — must match frontend capture rate
    AI_ASR_CHUNK_MS: int = 200                            # Audio chunk duration sent to ASR

    # TTS (Text-to-Speech)
    AI_TTS_MODEL: str = "tts-1"                           # tts-1, tts-1-hd, gpt-4o-mini-tts
    AI_TTS_VOICE: str = "nova"                            # alloy, echo, fable, onyx, nova, shimmer
    AI_TTS_SAMPLE_RATE: int = 24000                       # Hz — playback sample rate
    AI_TTS_CHUNK_MS: int = 250                            # Audio chunk duration for streaming

    # Voice Activity Detection (sent to frontend microphone)
    # 0.005 was too sensitive — ambient room noise (fan, breathing, keyboard)
    # registered as "speech" at ~0.008-0.05, which kept the backend silence
    # clock from ever reaching the 5s mark so "Are you there?" never fired.
    # 0.025 lets in clear speech but filters out typical background noise.
    AI_SILENCE_THRESHOLD: float = 0.025                   # Min audio level to count as speech
    AI_SILENCE_DURATION_MS: int = 2000                    # Silence ms before auto end-turn (natural pause ≈ 2s)

    # LLM → TTS Sentence Batching
    AI_MIN_SENTENCE_LENGTH: int = 20                      # Min chars before sending to TTS
    AI_MIN_TTS_LENGTH: int = 40                           # Min char buffer for TTS sentence flush

    # Noise Suppression (DeepFilterNet)
    AI_NOISE_SUPPRESSION_ENABLED: bool = True

    # Interview Closing Conditions
    AI_MAX_QUESTIONS: int = 15                            # End interview after N questions
    AI_MAX_DURATION_MINUTES: int = 30                     # End interview after N minutes

    # Redis (for Celery)
    REDIS_URL: str = ""  # Optional: Set in .env for background tasks

    # Admin/Upstream API
    ADMIN_API_URL: str = ""  # Required: Set in .env
    ADMIN_API_KEY: str = ""  # Optional: API key for control plane authentication (legacy)
    DATA_PLANE_API_KEY: str = ""  # Optional: API key for receiving webhooks from Control Plane
    INTERNAL_API_KEY: str = ""  # X-Internal-API-Key for all DP → CP internal calls

    # AI Usage Tracking (reports token/cost data to Control Plane)
    AI_USAGE_TRACKING_ENABLED: bool = True

    # File Storage
    UPLOAD_DIR: str = os.path.join(os.path.dirname(os.path.dirname(__file__)), "uploads")
    MAX_FILE_SIZE_MB: int = 3
    ALLOWED_FILE_TYPES: str = "pdf,doc,docx,rtf,txt"

    # AWS S3 / MinIO Object Storage
    USE_MINIO: bool = False  # Set to True to use S3/MinIO instead of local filesystem
    MINIO_ENDPOINT: str = ""  # e.g., "s3.eu-north-1.amazonaws.com" for AWS S3
    MINIO_ACCESS_KEY: str = ""  # AWS Access Key ID
    MINIO_SECRET_KEY: str = ""  # AWS Secret Access Key
    MINIO_BUCKET: str = "talentflow-resumes"  # S3 bucket name
    MINIO_SECURE: bool = True  # Always True for AWS S3
    MINIO_REGION: str = "eu-north-1"  # AWS region

    @property
    def ALLOWED_FILE_TYPES_LIST(self) -> list:
        return [ft.strip() for ft in self.ALLOWED_FILE_TYPES.split(",")]

    # Public-facing backend URL (used for email tracking pixels, etc.)
    # Set this in .env to your actual API domain, e.g. https://api.yourdomain.com
    BACKEND_URL: str = "http://localhost:8000"

    # SMTP Email Configuration - All credentials MUST come from environment
    SMTP_HOST: str = ""  # Required: Set in .env (e.g., "smtp.gmail.com")
    SMTP_PORT: int = 587
    SMTP_USER: str = ""  # Required: Set in .env
    SMTP_PASSWORD: str = ""  # Required: Set in .env (use app password for Gmail)
    SMTP_FROM_NAME: str = "TalentFlow"
    SMTP_FROM_EMAIL: str = ""  # Required: Set in .env

    # IMAP Bounce Monitor — defaults to Gmail IMAP using same credentials as SMTP
    # Set IMAP_HOST="" to disable bounce monitoring entirely
    IMAP_HOST: str = "imap.gmail.com"
    IMAP_PORT: int = 993
    IMAP_USER: str = ""   # Defaults to SMTP_USER if blank
    IMAP_PASSWORD: str = ""  # Defaults to SMTP_PASSWORD if blank
    BOUNCE_POLL_INTERVAL: int = 300  # Seconds between bounce mailbox checks (default 5 min)

    # Razorpay Payment Gateway
    RAZORPAY_KEY_ID: str = ""  # Required: Set in .env (rzp_test_* or rzp_live_*)
    RAZORPAY_KEY_SECRET: str = ""  # Required: Set in .env
    RAZORPAY_WEBHOOK_SECRET: str = ""  # Optional: For webhook signature verification

    # Alembic Configuration
    ALEMBIC_VERSION_TABLE: str = ""  # Required: Set in .env (e.g., "alembic_version_dataplane")

    # Subdomain-scoped login: base domain for tenant subdomains
    BASE_DOMAIN: str = "talentflow.data.mo.vc"  # Override in .env: BASE_DOMAIN=talentflow.data.mo.vc

    # CORS (comma-separated string in .env, converted to list)
    CORS_ORIGINS: str = ""  # Required: Set in .env (e.g., "http://localhost:3000,https://app.example.com")

    @property
    def CORS_ORIGINS_LIST(self) -> list:
        if not self.CORS_ORIGINS:
            # Default for development if not set
            return ["http://localhost:3000", "http://localhost:3001", "http://localhost:5173"]
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",")]

    # Frontend App URL (for generating links)
    APP_URL: str = ""  # Required: Set in .env (e.g., "https://app.talentflow.com")

    class Config:
        env_file = str(ENV_FILE_PATH)  # Use explicit path to .env
        case_sensitive = True

    def validate_required(self) -> None:
        """Validate that required environment variables are set"""
        required = {
            "DATABASE_HOST": self.DATABASE_HOST,
            "DATABASE_PORT": self.DATABASE_PORT,
            "DATABASE_NAME": self.DATABASE_NAME,
            "SHARED_DATABASE_NAME": self.SHARED_DATABASE_NAME,
            "DATABASE_USER": self.DATABASE_USER,
            "DATABASE_PASSWORD": self.DATABASE_PASSWORD,
            "JWT_SECRET_KEY": self.JWT_SECRET_KEY,
            "FRONTEND_URL": self.FRONTEND_URL,
            "SMTP_HOST": self.SMTP_HOST,
            "ALEMBIC_VERSION_TABLE": self.ALEMBIC_VERSION_TABLE,
        }
        missing = [k for k, v in required.items() if not v]
        if missing:
            raise ValueError(f"Missing required environment variables: {', '.join(missing)}. Check your .env file.")


@lru_cache()
def get_settings() -> Settings:
    s = Settings()
    # Resolve UPLOAD_DIR to absolute path (relative to project root where .env lives)
    # This ensures both FastAPI and Celery workers resolve the same path
    if not os.path.isabs(s.UPLOAD_DIR):
        project_root = str(CONFIG_DIR.parent)
        s.UPLOAD_DIR = os.path.abspath(os.path.join(project_root, s.UPLOAD_DIR))
    # Debug: Print loaded API keys
    print(f"[CONFIG] Settings loaded successfully")
    print(f"[CONFIG] UPLOAD_DIR resolved to: {s.UPLOAD_DIR}")
    print(f"[CONFIG] OPENAI_API_KEY: {'Set (' + s.OPENAI_API_KEY[:10] + '...)' if s.OPENAI_API_KEY else 'NOT SET'}")
    print(f"[CONFIG] GEMINI_API_KEY: {'Set' if s.GEMINI_API_KEY else 'NOT SET'}")
    return s


settings = get_settings()
