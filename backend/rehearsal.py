"""Verify the previous release's database using only the new application's imports."""

import os
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from database import db, engine, run_sync
from models import DocumentChunk, Job
from upgrade import migrate
from main import app

if not (
    os.getenv("CI") == "true"
    and engine.url.database == "folio_rehearsal"
    and engine.url.host == "localhost"
):
    raise SystemExit("Use the disposable CI database")
migrate()
migrate()
headers = {"Authorization": "Bearer " + os.environ["FIXTURE_TOKEN"]}
with TestClient(app) as client:

    def timeout(session):
        return session.scalar(text("SHOW statement_timeout"))

    assert run_sync(timeout) == "30s"
    assert client.portal.call(db, timeout) == "30s"
    docs = client.get("/api/documents/", headers=headers).raise_for_status().json()
    assert len(docs) == 1 and docs[0]["name"] == "old.txt"
    login = client.post(
        "/api/login/", json={"username": "reader", "password": "fixture-only-password"}
    ).raise_for_status()
    assert login.json()["token"]
    assert run_sync(lambda s: s.scalar(select(DocumentChunk)).embedding[0]) == 1.0
    assert (
        "Friday"
        in client.post("/api/chat/", headers=headers, json={"question": "Orchid"})
        .raise_for_status()
        .json()["answer"]
    )
    assert (
        client.delete(f"/api/documents/{docs[0]['id']}/", headers=headers).status_code
        == 204
    )
    assert run_sync(lambda s: s.scalar(select(Job.id))) is None
    assert run_sync(lambda s: s.scalar(select(DocumentChunk.id))) is None
    assert client.post("/api/logout/", headers=headers).status_code == 204
    assert client.get("/api/documents/", headers=headers).status_code == 401
