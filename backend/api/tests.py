from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient
from google.api_core.exceptions import ResourceExhausted
from google.protobuf.duration_pb2 import Duration
from google.rpc.error_details_pb2 import RetryInfo
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from main import app
from .database import get_db
from .models import Document
from .services.document_processor import chunk_pages


class DocumentModelTests(TestCase):
    def test_created_at_works_with_legacy_table_without_server_default(self):
        engine = create_engine("sqlite://")
        try:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        """
                        CREATE TABLE api_document (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            name VARCHAR(255) NOT NULL,
                            file_type VARCHAR(50) NOT NULL,
                            created_at DATETIME NOT NULL,
                            status VARCHAR(20) NOT NULL,
                            chunks_total INTEGER NOT NULL,
                            chunks_done INTEGER NOT NULL,
                            error_message TEXT NOT NULL
                        )
                        """
                    )
                )

            with Session(engine) as session:
                document = Document(
                    name="legacy-schema.txt",
                    file_type="txt",
                    status=Document.STATUS_PENDING,
                )
                session.add(document)
                session.commit()
                self.assertIsNotNone(document.created_at)
        finally:
            engine.dispose()


class DocumentChunkingTests(TestCase):
    def test_chunks_keep_page_metadata_and_parent_context(self):
        pages = [
            {
                "text": " ".join(
                    f"Sentence {index} explains how retrieval preserves context."
                    for index in range(page * 40, (page + 1) * 40)
                ),
                "page": page + 1,
            }
            for page in range(2)
        ]

        chunks = chunk_pages(pages)

        self.assertTrue(chunks)
        self.assertEqual([chunk["chunk_index"] for chunk in chunks], list(range(len(chunks))))
        self.assertEqual({chunk["page_number"] for chunk in chunks}, {1, 2})
        for chunk in chunks:
            self.assertIn(chunk["child_text"], chunk["parent_text"])


class ChatQuotaTests(TestCase):
    def test_chat_pipeline_returns_response(self):
        app.dependency_overrides[get_db] = lambda: None
        try:
            with (
                patch("main.initialize_database"),
                TestClient(app, base_url="http://localhost") as client,
                patch("api.routes.hybrid_retrieve", return_value=["candidate"]),
                patch("api.routes.rerank_chunks", return_value=["candidate"]),
                patch(
                    "api.routes.chat_with_context",
                    return_value={"answer": "Grounded answer [1]", "citations": []},
                ),
            ):
                response = client.post(
                    "/api/chat/",
                    json={"question": "What is in the document?", "top_k": 1},
                )
        finally:
            app.dependency_overrides.clear()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["answer"], "Grounded answer [1]")
        self.assertEqual(response.json()["sources_used"], 1)

    def test_document_status_serializes_sqlalchemy_model(self):
        document = SimpleNamespace(
            id=1,
            status="processing",
            chunks_total=10,
            chunks_done=4,
            error_message="",
        )
        app.dependency_overrides[get_db] = lambda: SimpleNamespace(
            get=lambda model, document_id: document
        )
        try:
            with (
                patch("main.initialize_database"),
                TestClient(app, base_url="http://localhost") as client,
            ):
                response = client.get("/api/documents/1/status/")
        finally:
            app.dependency_overrides.clear()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["chunks_done"], 4)

    def test_invalid_chat_payload_returns_bad_request(self):
        app.dependency_overrides[get_db] = lambda: None
        try:
            with patch("main.initialize_database"), TestClient(
                app, base_url="http://localhost"
            ) as client:
                response = client.post("/api/chat/", json={"question": ""})
        finally:
            app.dependency_overrides.clear()

        self.assertEqual(response.status_code, 400)
        self.assertIn("question", response.json())

    def request_with_failure(self, error):
        app.dependency_overrides[get_db] = lambda: None
        try:
            with (
                patch("main.initialize_database"),
                TestClient(app, base_url="http://localhost") as client,
                patch("api.routes.hybrid_retrieve", side_effect=error),
            ):
                return client.post(
                    "/api/chat/", json={"question": "What is in the document?"}
                )
        finally:
            app.dependency_overrides.clear()

    def test_quota_response_uses_provider_retry_delay(self):
        error = ResourceExhausted(
            "Quota exceeded",
            details=[RetryInfo(retry_delay=Duration(seconds=45, nanos=715587848))],
        )
        response = self.request_with_failure(error)

        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json()["retry_after"], 46)
        self.assertEqual(response.headers["Retry-After"], "46")
        self.assertIn("Try again in 46 seconds", response.json()["error"])

    def test_quota_response_without_retry_delay(self):
        response = self.request_with_failure(ResourceExhausted("Quota exceeded"))

        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json()["retry_after"], 60)
        self.assertEqual(response.headers["Retry-After"], "60")

    def test_other_errors_remain_server_errors(self):
        response = self.request_with_failure(RuntimeError("Unexpected failure"))

        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()["error"], "Unexpected failure")


if __name__ == "__main__":
    import unittest

    unittest.main()
