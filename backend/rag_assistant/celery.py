"""Celery application configured independently of a web framework."""

from celery import Celery

from api.config import settings

app = Celery(
    "rag_assistant",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
)
app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
)
app.autodiscover_tasks(["api"])
