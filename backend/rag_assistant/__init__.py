"""Only initialize Celery when running the archived Django stack."""
import os

if os.getenv("DJANGO_SETTINGS_MODULE") == "rag_assistant.settings":
    from .celery import app as celery_app

    __all__ = ("celery_app",)
