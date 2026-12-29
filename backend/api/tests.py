import asyncio, os, httpx
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from django.test import TransactionTestCase
from django.db import connections
from django.contrib.auth.models import User
from django.utils.timezone import now
from fastapi.testclient import TestClient
from main import app
from controls import reserve, Fault
from api.models import Job, Document, DocumentChunk, Usage, Access
from worker import run_one
from provider import call
from pipeline import retrieve, REFUSAL


@patch.dict(os.environ, GEMINI_API_KEY="test")
@patch("pipeline.OFFLINE", True)
@patch("worker.OFFLINE", True)
class Contracts(TransactionTestCase):
    def setUp(self):
        offline = patch("main.OFFLINE", True)
        offline.start()
        self.addCleanup(offline.stop)
        self.a = User.objects.create_user("alice", password="test-only")
        self.b = User.objects.create_user("bob", password="test-only")
        self.client = TestClient(app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.headers = self.login("alice")

    def login(self, user):
        r = self.client.post(
            "/api/login/", json=dict(username=user, password="test-only")
        )
        return {"Authorization": "Bearer " + r.json()["token"]}

    def upload(self):
        return self.client.post(
            "/api/documents/upload/",
            headers=self.headers,
            files={"file": ("rules.txt", b"Orchid closes Friday.")},
        )

    def chat(self):
        return self.client.post(
            "/api/chat/",
            headers=self.headers,
            json={"question": "When does Orchid close?"},
        )

    def test_flow(self):
        self.assertEqual(self.client.get("/api/documents/").status_code, 401)
        old = Document.objects.create(name="legacy.txt", status="done")
        self.assertEqual(
            self.client.get("/api/documents/", headers=self.headers).json(), []
        )
        old.owner = self.a
        old.save()
        r = self.upload()
        self.assertEqual(r.status_code, 202, r.text)
        pk = r.json()["id"]
        self.assertEqual(self.upload().json()["id"], pk)
        self.assertEqual(Job.objects.count(), 1)
        self.assertTrue(asyncio.run(run_one(None)))
        self.assertFalse(asyncio.run(run_one(None)))
        self.assertEqual(DocumentChunk.objects.count(), 1)
        self.assertIn("Friday", self.chat().json()["answer"])
        self.assertEqual(self.chat().headers["X-Cache"], "exact")
        other = self.login("bob")
        for method, path in [("get", "status/"), ("delete", "")]:
            self.assertEqual(
                getattr(self.client, method)(
                    f"/api/documents/{pk}/" + path, headers=other
                ).status_code,
                404,
            )
        DocumentChunk.objects.update(text="Monday", parent_text="Orchid closes Monday")
        self.assertNotIn("Friday", self.chat().text)
        Document.objects.filter(pk=pk).update(owner=self.b)
        self.assertEqual(self.chat().json()["answer"], REFUSAL)
        self.client.post("/api/logout/", headers=self.headers)
        self.assertEqual(self.chat().status_code, 401)

    def test_expiry_and_backpressure(self):
        with patch.dict(os.environ, QUEUE_SIZE="0"):
            self.assertEqual(self.upload().status_code, 503)
            self.assertFalse(Document.objects.exists())
        Access.objects.update(expires=now())
        self.assertEqual(self.chat().status_code, 401)

    def test_cache_counts(self):
        with patch.dict(os.environ, USER_RPM="2"):
            self.chat()
            self.chat()
            self.assertEqual(self.chat().headers["Retry-After"], "60")

    def test_replicas(self):
        def attempt(i):
            try:
                reserve(i, "mock", 60)
                return True
            except Fault:
                return False
            finally:
                connections.close_all()

        with patch.dict(os.environ, PROVIDER_TPM="100"), ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(attempt, [1, 2])), 1)

    def test_vectors(self):
        for owner, v in [(self.b, 1), (self.a, 0.99)]:
            d = Document.objects.create(name="vector", owner=owner, status="done")
            DocumentChunk.objects.create(
                document=d,
                text="vector",
                embedding=[v, 0.1] + [0] * 766,
                chunk_index=0,
                page_number=7,
            )
        results = retrieve(self.a.pk, "unrelated", [1.0, 0.0] + [0.0] * 766, 3)
        self.assertEqual(
            [(c.document.owner_id, c.page_number) for c in results], [(self.a.pk, 7)]
        )

    @patch.dict(os.environ, GEMINI_API_KEY="test")
    def test_provider(self):
        async def scenario():
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda r: httpx.Response(
                        200,
                        json={
                            "candidates": [{"content": {"parts": [{"text": "ok"}]}}],
                            "usageMetadata": {
                                "promptTokenCount": 3,
                                "totalTokenCount": 5,
                            },
                        },
                    )
                )
            ) as client:
                await call(client, 1, "hello")
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda r: httpx.Response(
                        429, json={"error": {"details": [{"retryDelay": "45.72s"}]}}
                    )
                )
            ) as client:
                with self.assertRaises(Fault) as error:
                    await call(client, 1, "hello")
                self.assertEqual(error.exception.delay, 46)
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(lambda r: httpx.Response(503))
            ) as client:
                for i in range(3):
                    with self.assertRaises(Fault):
                        await call(client, 1, "hello")

        asyncio.run(scenario())
        self.assertEqual(Usage.objects.get(outcome="ok").tokens, 5)
        self.assertEqual(Usage.objects.filter(outcome="failure").count(), 4)

    def test_duplicate_chat_and_invalid_upload(self):
        path = "/api/chat/"
        headers = {**self.headers, "Idempotency-Key": "once"}
        for mode in ["miss", "exact"]:
            self.assertEqual(
                self.client.post(
                    path, headers=headers, json={"question": "Hello"}
                ).headers["x-cache"],
                mode,
            )
        self.assertEqual(
            self.client.post(
                path, headers=headers, json={"question": "Changed"}
            ).status_code,
            409,
        )
        bad = self.client.post(
            "/api/documents/upload/",
            headers=headers,
            files={"file": ("fake.pdf", b"Hello")},
        )
        self.assertEqual(bad.status_code, 400)

    def test_semantic_isolation(self):
        from api.models import Memo
        from pipeline import semantic
        from datetime import timedelta

        Memo.objects.create(
            key="key",
            scope="a",
            fingerprint="x",
            answer={"answer": "private"},
            vector=[1.0, 0.0],
            expires=now() + timedelta(seconds=30),
        )
        self.assertIsNone(semantic("b", [1.0, 0.0]))
        self.assertEqual(semantic("a", [1.0, 0.0])["answer"], "private")

    def test_dead_letter(self):
        self.upload()
        Job.objects.update(state="running", attempts=5, result={"failures": 4})
        asyncio.run(run_one(None))
        self.assertEqual(Job.objects.get().state, "dead")
        self.assertFalse(Job.objects.get().payload)
        self.assertEqual(Document.objects.get().status, "failed")

    def test_hybrid_checkpoint_and_citations(self):
        from unittest.mock import AsyncMock

        text = b"Orchid closes Friday. Hello. One. Two. Three. Four."
        self.client.post(
            "/api/documents/upload/",
            headers=self.headers,
            files={"file": ("week.txt", text)},
        )
        vec = [1.0] + [0.0] * 767
        with (
            patch("worker.OFFLINE", False),
            patch(
                "worker.call",
                new=AsyncMock(side_effect=[vec, Fault(429, "wait", 1), vec]),
            ),
        ):
            asyncio.run(run_one(None))
            self.assertEqual(DocumentChunk.objects.count(), 1)
            self.assertEqual(self.chat().json()["answer"], REFUSAL)
            Job.objects.update(due=now())
            asyncio.run(run_one(None))
        self.assertEqual(
            list(DocumentChunk.objects.values_list("chunk_index", flat=True)), [0, 1]
        )
        with (
            patch("pipeline.OFFLINE", False),
            patch(
                "pipeline.call",
                new=AsyncMock(
                    side_effect=["closing", vec, "Friday [1]", "when", vec, "Wrong [9]"]
                ),
            ),
        ):
            self.assertEqual(
                self.chat().json()["citations"][0]["document_name"], "week.txt"
            )
            r = self.client.post(
                "/api/chat/",
                headers=self.headers,
                json={"question": "Orchid schedule?"},
            )
            self.assertEqual(r.json()["answer"], REFUSAL)

    def test_resume_summary(self):
        from unittest.mock import AsyncMock

        question = "Summarize the document in five points."

        def ask(q=question):
            return self.client.post(
                "/api/chat/", headers=self.headers, json={"question": q}
            )

        doc = Document.objects.create(
            owner=self.a, name="resume.pdf", status="processing"
        )
        self.assertEqual(ask().status_code, 409)
        doc.status = "done"
        doc.save()
        for i in range(11):
            DocumentChunk.objects.create(
                document=doc,
                chunk_index=i,
                text=f"Built project {i}.",
                page_number=i + 1,
            )
        private = Document.objects.create(
            owner=self.b, name="private.pdf", status="done"
        )
        DocumentChunk.objects.create(
            document=private, chunk_index=0, text="Hidden details."
        )
        self.assertEqual(ask("Summarize private.pdf").status_code, 404)
        self.assertEqual(retrieve(self.a.pk, question, None, 5), [])
        response = ask().json()
        self.assertEqual(response["sources_used"], 5)
        self.assertIn("project 10", response["answer"])
        self.assertNotIn("Hidden", str(response))
        with (
            patch("pipeline.OFFLINE", False),
            patch(
                "pipeline.call", new=AsyncMock(return_value="Built project 10. [5]")
            ) as model,
        ):
            result = ask().json()
            self.assertEqual(result["citations"][0]["page_number"], 11)
            model.assert_awaited_once()
            self.assertNotIn("Hidden", model.await_args.args[2])
        Document.objects.create(owner=self.a, name="notes.txt", status="done")
        self.assertEqual(ask().status_code, 409)
        self.assertEqual(ask("Summarize resume.pdf in five points.").status_code, 200)

    def test_evaluation(self):
        from controls import enqueue
        from pipeline import corpus
        from unittest.mock import AsyncMock

        job = enqueue(self.a.pk, b'["q","a",["e"]]', scope=corpus(self.a.pk))
        with (
            patch("worker.OFFLINE", False),
            patch(
                "worker.call",
                new=AsyncMock(
                    return_value='{"correctness":1,"groundedness":1,"citations":1}'
                ),
            ),
        ):
            asyncio.run(run_one(None))
        path = f"/api/evaluations/{job.pk}/"
        self.assertEqual(
            self.client.get(path, headers=self.headers).json()["result"]["citations"], 1
        )
        self.assertEqual(
            self.client.get(path, headers=self.login("bob")).status_code, 404
        )
