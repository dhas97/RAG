"""Application settings shared by the FastAPI server and Celery worker."""

import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy.engine import URL, make_url

load_dotenv(Path(__file__).resolve().parents[1] / ".env")


def _database_url() -> URL:
    configured_url = os.getenv("DATABASE_URL")
    if configured_url:
        return make_url(configured_url)

    return URL.create(
        "postgresql+psycopg2",
        username=os.getenv("POSTGRES_USER", "raguser"),
        password=os.getenv("POSTGRES_PASSWORD", ""),
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=int(os.getenv("POSTGRES_PORT", "5432")),
        database=os.getenv("POSTGRES_DB", "ragdb"),
        query={"sslmode": os.getenv("POSTGRES_SSLMODE", "prefer")},
    )


class Settings:
    gemini_api_key = os.getenv("GEMINI_API_KEY", "")
    database_url = _database_url()
    debug = os.getenv("DEBUG", "True").lower() == "true"
    allowed_hosts = [
        host.strip()
        for host in os.getenv("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
        if host.strip()
    ]
    cors_allowed_origins = [
        origin.strip()
        for origin in os.getenv(
            "CORS_ALLOWED_ORIGINS",
            "http://localhost:5173,http://localhost:3000",
        ).split(",")
        if origin.strip()
    ]
    celery_broker_url = os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/0")
    celery_result_backend = os.getenv(
        "CELERY_RESULT_BACKEND",
        os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/0"),
    )


settings = Settings()
