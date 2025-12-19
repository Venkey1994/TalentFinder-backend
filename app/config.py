"""
TalentFlow Configuration
"""
from pydantic_settings import BaseSettings
from functools import lru_cache
from typing import Optional


class Settings(BaseSettings):
    # Application
    APP_NAME: str = "TalentFlow API"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = False
    ENVIRONMENT: str = "development"

    # Database
    DATABASE_HOST: str = "143.1.1.102"
    DATABASE_PORT: int = 5432
    DATABASE_NAME: str = "talentflow_recruiter"
    DATABASE_USER: str = "talentflow"
    DATABASE_PASSWORD: str = "test1234"

    @property
    def DATABASE_URL(self) -> str:
        return f"postgresql+asyncpg://{self.DATABASE_USER}:{self.DATABASE_PASSWORD}@{self.DATABASE_HOST}:{self.DATABASE_PORT}/{self.DATABASE_NAME}"

    @property
    def DATABASE_URL_SYNC(self) -> str:
        return f"postgresql://{self.DATABASE_USER}:{self.DATABASE_PASSWORD}@{self.DATABASE_HOST}:{self.DATABASE_PORT}/{self.DATABASE_NAME}"

    # JWT Authentication
    JWT_SECRET_KEY: str = "your-super-secret-key-change-in-production"
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    JWT_REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # OpenAI / LLM
    OPENAI_API_KEY: Optional[str] = None
    EMBEDDING_MODEL: str = "text-embedding-ada-002"
    LLM_MODEL: str = "gpt-4-turbo-preview"

    # Redis (for Celery)
    REDIS_URL: str = "redis://localhost:6379/0"

    # Admin/Upstream API
    ADMIN_API_URL: str = "https://talentflowapi.mo.vc/api/v1"

    # File Storage
    UPLOAD_DIR: str = "./uploads"
    MAX_FILE_SIZE_MB: int = 10
    ALLOWED_FILE_TYPES: str = "pdf,doc,docx"

    @property
    def ALLOWED_FILE_TYPES_LIST(self) -> list:
        return [ft.strip() for ft in self.ALLOWED_FILE_TYPES.split(",")]

    # SMTP Email Configuration
    SMTP_HOST: str = "smtp.gmail.com"
    SMTP_PORT: int = 587
    SMTP_USER: str = "xmediaflutterflow1@gmail.com"
    SMTP_PASSWORD: str = "pmdp ogzz zhax enph"
    SMTP_FROM_NAME: str = "TalentFlow"
    SMTP_FROM_EMAIL: str = "xmediaflutterflow1@gmail.com"

    # CORS (comma-separated string in .env, converted to list)
    CORS_ORIGINS: str = "http://localhost:3000,http://localhost:3001,http://localhost:5173"

    @property
    def CORS_ORIGINS_LIST(self) -> list:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",")]

    class Config:
        env_file = ".env"
        case_sensitive = True


@lru_cache()
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
