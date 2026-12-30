import asyncio, os, httpx
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
import secrets, unittest
from sqlalchemy import select, update, delete, func

if os.getenv("CI") == "true" and os.getenv("TEST_DATABASE") == "folio_tests":
    os.environ.update(
        POSTGRES_DB="folio_tests",
        NEON_URL="",
        LOCAL_SQLITE="",
        POSTGRES_HOST="127.0.0.1",
        POSTGRES_PORT="5432",
    )
else:
    os.environ["LOCAL_SQLITE"] = "test-" + secrets.token_hex(6) + ".sqlite3"
os.environ.update(SECRET_KEY=secrets.token_hex(32), EXTRACTIVE_ONLY="1")
from models import User, Base, now
from auth import create_user
from database import run_sync, insert, engine
from upgrade import migrate
from fastapi.testclient import TestClient
from main import app
from controls import reserve, Fault
from models import Job, Document, DocumentChunk, Usage, Access
from worker import run_one
from provider import call
from pipeline import retrieve, REFUSAL


def add(entity, **values):
    return run_sync(insert, entity, **values)


def execute(statement):
    run_sync(lambda s: s.execute(statement))


def count(entity):
    return run_sync(lambda s: s.scalar(select(func.count()).select_from(entity)))


def first(entity):
    return run_sync(lambda s: s.scalar(select(entity)))


@patch.dict(os.environ, GEMINI_API_KEY="test")
@patch("pipeline.OFFLINE", True)
@patch("worker.OFFLINE", True)
class Contracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if engine.dialect.name == "postgresql":
            assert engine.url.database == "folio_tests"
            from sqlalchemy import inspect

            if inspect(engine).get_table_names():
                raise RuntimeError("Expected an empty test database")
        migrate()

    def tearDown(self):
        for table in reversed(Base.metadata.sorted_tables):
            execute(delete(table))

    def setUp(self):
        offline = patch("main.OFFLINE", True)
        offline.start()
        self.addCleanup(offline.stop)
        self.a = create_user("alice", password="test-password-only")
        self.b = create_user("bob", password="test-password-only")
        self.client = TestClient(app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.headers = self.login("alice")

    def login(self, user):
        r = self.client.post(
            "/api/login/", json=dict(username=user, password="test-password-only")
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
        old = add(Document, name="legacy.txt", status="done")
        self.assertEqual(
            self.client.get("/api/documents/", headers=self.headers).json(), []
        )
        execute(
            update(Document).where(Document.id == old.id).values(owner_id=self.a.id)
        )
        r = self.upload()
        self.assertEqual(r.status_code, 202, r.text)
        pk = r.json()["id"]
        self.assertEqual(self.upload().json()["id"], pk)
        self.assertEqual(count(Job), 1)
        self.assertTrue(asyncio.run(run_one(None)))
        self.assertFalse(asyncio.run(run_one(None)))
        self.assertEqual(count(DocumentChunk), 1)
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
        execute(
            update(DocumentChunk).values(
                text="Monday", parent_text="Orchid closes Monday"
            )
        )
        self.assertNotIn("Friday", self.chat().text)
        execute(update(Document).where(Document.id == pk).values(owner_id=self.b.id))
        self.assertEqual(self.chat().json()["answer"], REFUSAL)
        self.client.post("/api/logout/", headers=self.headers)
        self.assertEqual(self.chat().status_code, 401)

    def test_expiry_and_backpressure(self):
        with patch.dict(os.environ, QUEUE_SIZE="0"):
            self.assertEqual(self.upload().status_code, 503)
            self.assertFalse(count(Document))
        execute(update(Access).values(expires=now()))
        self.assertEqual(self.chat().status_code, 401)

    def test_cache_counts(self):
        with patch.dict(os.environ, USER_RPM="2"):
            self.chat()
            self.chat()
            self.assertEqual(self.chat().headers["Retry-After"], "60")

    def test_replicas(self):
        def attempt(i):
            try:
                run_sync(reserve, i, "mock", 60)
                return True
            except Fault:
                return False

        with patch.dict(os.environ, PROVIDER_TPM="100"), ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(attempt, [1, 2])), 1)

    def test_vectors(self):
        for owner, v in [(self.b, 1), (self.a, 0.99)]:
            d = add(Document, name="vector", owner_id=owner.id, status="done")
            add(
                DocumentChunk,
                document_id=d.id,
                text="vector",
                embedding=[v, 0.1] + [0] * 766,
                chunk_index=0,
                page_number=7,
            )
        results = run_sync(
            retrieve, self.a.id, "unrelated", [1.0, 0.0] + [0.0] * 766, 3
        )
        self.assertEqual(
            [(c.document.owner_id, c.page_number) for c in results], [(self.a.id, 7)]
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
        self.assertEqual(
            run_sync(lambda s: s.scalar(select(Usage.tokens).filter_by(outcome="ok"))),
            5,
        )
        self.assertEqual(
            run_sync(
                lambda s: s.scalar(
                    select(func.count(Usage.id)).filter_by(outcome="failure")
                )
            ),
            4,
        )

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
        from models import Memo
        from pipeline import semantic
        from datetime import timedelta

        add(
            Memo,
            key="key",
            scope="a",
            fingerprint="x",
            answer={"answer": "private"},
            vector=[1.0, 0.0],
            expires=now() + timedelta(seconds=30),
        )
        self.assertIsNone(run_sync(semantic, "b", [1.0, 0.0]))
        self.assertEqual(run_sync(semantic, "a", [1.0, 0.0])["answer"], "private")

    def test_dead_letter(self):
        self.upload()
        execute(update(Job).values(state="running", attempts=5, result={"failures": 4}))
        asyncio.run(run_one(None))
        self.assertEqual(first(Job).state, "dead")
        self.assertFalse(first(Job).payload)
        self.assertEqual(first(Document).status, "failed")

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
            self.assertEqual(count(DocumentChunk), 1)
            self.assertEqual(self.chat().json()["answer"], REFUSAL)
            execute(update(Job).values(due=now()))
            asyncio.run(run_one(None))
        self.assertEqual(
            run_sync(
                lambda s: s.scalars(
                    select(DocumentChunk.chunk_index).order_by(
                        DocumentChunk.chunk_index
                    )
                ).all()
            ),
            [0, 1],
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

        doc = add(Document, owner_id=self.a.id, name="resume.pdf", status="processing")
        self.assertEqual(ask().status_code, 409)
        doc.status = "done"
        execute(update(Document).where(Document.id == doc.id).values(status="done"))
        for i in range(11):
            add(
                DocumentChunk,
                document_id=doc.id,
                chunk_index=i,
                text=f"Built project {i}.",
                page_number=i + 1,
            )
        private = add(Document, owner_id=self.b.id, name="private.pdf", status="done")
        add(
            DocumentChunk, document_id=private.id, chunk_index=0, text="Hidden details."
        )
        self.assertEqual(ask("Summarize private.pdf").status_code, 404)
        self.assertEqual(run_sync(retrieve, self.a.id, question, None, 5), [])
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
        add(Document, owner_id=self.a.id, name="notes.txt", status="done")
        self.assertEqual(ask().status_code, 409)
        self.assertEqual(ask("Summarize resume.pdf in five points.").status_code, 200)

    def test_evaluation(self):
        from controls import enqueue
        from pipeline import corpus
        from unittest.mock import AsyncMock

        job = run_sync(
            enqueue, self.a.id, b'["q","a",["e"]]', scope=run_sync(corpus, self.a.id)
        )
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
        path = f"/api/evaluations/{job.id}/"
        self.assertEqual(
            self.client.get(path, headers=self.headers).json()["result"]["citations"], 1
        )
        self.assertEqual(
            self.client.get(path, headers=self.login("bob")).status_code, 404
        )

    def test_delete_cascade_and_metrics(self):
        pk = self.upload().json()["id"]
        asyncio.run(run_one(None))
        self.assertEqual(
            self.client.delete(
                f"/api/documents/{pk}/", headers=self.headers
            ).status_code,
            204,
        )
        self.assertEqual(count(DocumentChunk) + count(Document) + count(Job), 0)
        self.assertEqual(self.client.get("/metrics").status_code, 401)
        self.assertEqual(
            self.client.get("/metrics", headers=self.headers).status_code, 403
        )
        with patch.dict(os.environ, ADMIN_USERNAME="alice"):
            self.assertIn(
                "rag_calls", self.client.get("/metrics", headers=self.headers).text
            )

    @patch.dict(os.environ, ADMIN_USERNAME="alice")
    def test_invites_and_dashboard(self):
        from models import Invitation

        path = "/api/admin/invites/"
        dashboard = "/api/admin/dashboard/"
        other = self.login("bob")
        self.assertEqual(self.client.get(dashboard, headers=other).status_code, 403)
        self.assertEqual(self.client.post(path, headers=other).status_code, 403)
        self.assertEqual(
            self.client.get(dashboard, headers=self.headers).status_code, 200
        )

        def invite():
            return self.client.post(path, headers=self.headers).json()

        def redeem(link):
            return self.client.post(
                "/api/register/",
                json={
                    "username": "guest",
                    "invite": link["token"],
                    "password": "guest-test-password",
                },
            ).status_code

        link = invite()
        self.assertNotIn(
            link["token"], self.client.get(path, headers=self.headers).text
        )
        self.assertNotEqual(first(Invitation).digest, link["token"])
        self.assertEqual(
            self.client.delete(
                path + str(link["id"]) + "/", headers=self.headers
            ).status_code,
            204,
        )
        self.assertEqual(redeem(link), 400)
        expired = invite()
        execute(update(Invitation).values(expires=now()))
        self.assertEqual(redeem(expired), 400)
        link = invite()
        self.assertEqual(redeem(link), 201)
        self.assertEqual(redeem(link), 400)
        self.assertFalse(
            run_sync(
                lambda s: s.scalar(select(User).filter_by(username="guest"))
            ).is_staff
        )
        self.assertEqual(self.client.get(path, headers=self.headers).json(), [])

    def test_search_index_visibility(self):
        doc = add(Document, owner_id=self.a.id, name="index.txt", status="done")
        add(DocumentChunk, document_id=doc.id, chunk_index=0, text="Albion relay")
        self.assertEqual(len(run_sync(retrieve, self.a.id, "Albion", None, 3)), 1)
        self.assertEqual(run_sync(retrieve, self.b.id, "Albion", None, 3), [])
        execute(update(DocumentChunk).values(text="Juniper shuttle"))
        self.assertEqual(run_sync(retrieve, self.a.id, "Albion", None, 3), [])
        self.assertEqual(len(run_sync(retrieve, self.a.id, "Juniper", None, 3)), 1)
        if engine.dialect.name == "postgresql":
            from sqlalchemy import inspect

            self.assertIn(
                "chunk_fts_gin",
                {i["name"] for i in inspect(engine).get_indexes("api_documentchunk")},
            )

    def test_ranking_benchmark(self):
        from ranking_benchmark import compare

        results = compare()
        self.assertEqual(results["baseline"]["queries"], 80)
        self.assertGreater(results["baseline"]["recall3"], 0.7)

    def test_password_change_revokes_session(self):
        from auth import hasher

        execute(
            update(User)
            .where(User.id == self.a.id)
            .values(password=hasher.hash("replacement password"))
        )
        self.assertEqual(self.chat().status_code, 401)
