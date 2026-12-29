"""Shared FastAPI and database worker settings. No Django HTTP routes."""

import os
from dotenv import load_dotenv

load_dotenv()
env = os.getenv
SECRET_KEY = os.environ["SECRET_KEY"]
if len(SECRET_KEY) < 32:
    raise RuntimeError("Provide a random SECRET_KEY of at least 32 characters")
INSTALLED_APPS = ["django.contrib.contenttypes", "django.contrib.auth", "api"]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = "UTC"
DATABASES = {
    "default": dict(
        ENGINE="django.db.backends.postgresql",
        NAME=env("POSTGRES_DB", "ragdb"),
        USER=env("POSTGRES_USER", "raguser"),
        PASSWORD=env("POSTGRES_PASSWORD"),
        HOST=env("POSTGRES_HOST", "localhost"),
        PORT=env("POSTGRES_PORT", "5432"),
        OPTIONS=dict(
            connect_timeout=5,
            sslmode=env("POSTGRES_SSLMODE", "prefer"),
            options="-c statement_timeout=30000",
        ),
    )
}
if env("NEON_URL") and not env("LOCAL_SQLITE"):
    import certifi
    from neon_config import parse_neon_url

    params = parse_neon_url(env("NEON_URL"))
    DATABASES["default"].update(
        NAME=params["dbname"],
        USER=params["user"],
        PASSWORD=params["password"],
        HOST=params["host"],
        PORT=params.get("port", "5432"),
        OPTIONS={
            "sslmode": "verify-full",
            "sslrootcert": certifi.where(),
            "channel_binding": params.get("channel_binding", "prefer"),
            "connect_timeout": 15,
        },
    )
elif env("LOCAL_SQLITE"):
    MIGRATION_MODULES = {"api": None}
    DATABASES = {
        "default": dict(
            ENGINE="django.db.backends.sqlite3",
            NAME=env("LOCAL_SQLITE"),
            OPTIONS=dict(transaction_mode="IMMEDIATE", timeout=15),
        )
    }

    DATABASES["default"]["TEST"] = {"NAME": "test-runtime.sqlite3"}
