"""CI only. Build an isolated PostgreSQL fixture using historical migrations."""

import bootstrap  # noqa: F401
import os, secrets
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.contrib.auth.hashers import make_password
from django.core.management import call_command

if (
    os.getenv("CI") != "true"
    or connection.settings_dict["NAME"] != "folio_rehearsal"
    or connection.introspection.table_names()
):
    raise SystemExit("Requires an empty disposable CI database")
targets = [
    ("api", "0003_document_status"),
    ("auth", "0012_alter_user_first_name_max_length"),
]
executor = MigrationExecutor(connection)
executor.migrate(targets)
apps = executor.loader.project_state(targets).apps
password = secrets.token_urlsafe()
user = apps.get_model("auth", "User").objects.create(
    username="reader", password=make_password(password)
)
doc = apps.get_model("api", "Document").objects.create(name="old.txt", status="done")
apps.get_model("api", "DocumentChunk").objects.create(
    document=doc, chunk_index=0, text="Orchid Friday", embedding=[1.0] + [0.0] * 767
)
call_command("migrate", interactive=False)
from main import app, Document
from fastapi.testclient import TestClient

with TestClient(app) as client:
    token = client.post(
        "/api/login/", json=dict(username=user.username, password=password)
    ).json()["token"]
    headers = {"Authorization": "Bearer " + token}
    assert client.get("/api/documents/", headers=headers).json() == []
    Document.objects.filter(pk=doc.pk, owner=None).update(owner_id=user.pk)
    assert (
        "Friday"
        in client.post(
            "/api/chat/", headers=headers, json={"question": "Orchid"}
        ).json()["answer"]
    )
    assert Document.objects.get().chunks.get().embedding[0] == 1.0
