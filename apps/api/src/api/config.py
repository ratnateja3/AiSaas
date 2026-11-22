from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic_settings import BaseSettings, SettingsConfigDict

# Locate root .env relative to this file
_root_env = Path(__file__).resolve().parents[4] / ".env"
_local_env = Path(".env")


class Settings(BaseSettings):
    ENVIRONMENT: str = "development"
    DEBUG: bool = False
    SERVICE_NAME: str = "api"
    API_PORT: int = 8000
    LOG_LEVEL: str = "INFO"

    # Database
    DATABASE_URL: str = (
        "postgresql+asyncpg://postgres:postgres@localhost:5432/sarvam_calling"
    )
    DATABASE_SYNC_URL: str = (
        "postgresql+psycopg2://postgres:postgres@localhost:5432/sarvam_calling"
    )

    # Redis
    REDIS_URL: str = "redis://localhost:6379/0"

    # Storage (MinIO / S3)
    MINIO_ENDPOINT: str = "localhost:9000"
    MINIO_ROOT_USER: str = "minioadmin"
    MINIO_ROOT_PASSWORD: str = "minioadmin"
    MINIO_SECURE: bool = False
    MINIO_BUCKET: str = "sarvam-recordings"

    # Sarvam AI
    SARVAM_API_KEY: Optional[str] = None

    # Telephony (Twilio / Exotel / Plivo)
    TWILIO_ACCOUNT_SID: Optional[str] = None
    TWILIO_AUTH_TOKEN: Optional[str] = None
    TWILIO_PHONE_NUMBER: Optional[str] = None
    TEST_PHONE_NUMBER: Optional[str] = None

    EXOTEL_API_KEY: Optional[str] = None
    EXOTEL_API_TOKEN: Optional[str] = None
    EXOTEL_SUB_DOMAIN: Optional[str] = "api.exotel.com"
    EXOTEL_ACCOUNT_SID: Optional[str] = None

    PLIVO_AUTH_ID: Optional[str] = None
    PLIVO_AUTH_TOKEN: Optional[str] = None

    # Public URLs & Security
    PUBLIC_BASE_URL: str = "http://localhost:8000"
    SECRET_KEY: str = "dev-sarvam-secret-key-32-chars-minimum"
    USE_MOCK_PROVIDERS: bool = False
    TWILIO_SAY_TEST: bool = False
    TWILIO_STREAM_TEST: bool = False
    TWILIO_STREAM_TEST_URL: str = ""

    model_config = SettingsConfigDict(
        env_file=(_root_env, _local_env),
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
