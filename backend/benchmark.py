"""Loopback smoke, quality and load test using two APIs and a worker."""

import os, secrets, socket, time, threading, json, statistics, subprocess, sys
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import httpx, uvicorn
from fastapi.staticfiles import StaticFiles


def start(stack, app):
    sock = stack.enter_context(socket.socket())
    sock.bind(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error"))
    t = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    t.start()
    stack.callback(t.join, 5)
    stack.callback(setattr, server, "should_exit", True)
    for _ in range(100):
        if server.started:
            return "http://127.0.0.1:" + str(sock.getsockname()[1])
        time.sleep(0.05)
    raise RuntimeError("Startup timeout")


def child(stack, *args):
    proc = subprocess.Popen([sys.executable, *args], stdout=subprocess.DEVNULL)
    stack.callback(proc.wait, 10)
    stack.callback(proc.terminate)
    return proc


def run():
    live = "--live-quality" in sys.argv
    os.environ.update(
        SECRET_KEY=secrets.token_hex(32),
        LOCAL_SQLITE="bench-" + secrets.token_hex(6) + ".sqlite3",
        EXTRACTIVE_ONLY="0" if live else "1",
        USER_RPM="300",
        DJANGO_SETTINGS_MODULE="runtime",
    )
    import main
    from django.core.management import call_command
    from pipeline import retrieve, REFUSAL
    from provider import call
    import asyncio

    async def query_vector(question):
        async with httpx.AsyncClient(timeout=20) as provider:
            return await call(provider, owner.pk, question, "RETRIEVAL_QUERY")

    call_command("migrate", run_syncdb=True, verbosity=0)
    password = secrets.token_urlsafe()
    owner = main.User.objects.create_user("reader", password=password)
    main.User.objects.create_user("other", password=password)
    main.app.mount("/", StaticFiles(directory="../frontend/dist", html=True))
    with ExitStack() as stack:
        url = start(stack, main.app)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        second = "http://127.0.0.1:" + str(port)
        replica = child(
            stack, "-m", "uvicorn", "main:app", "--port", str(port), "--no-access-log"
        )
        worker = child(stack, "worker.py")
        client = stack.enter_context(
            httpx.Client(base_url=url, trust_env=False, timeout=100)
        )
        assert client.get("/").status_code == 200 and client.get("/ready").is_success
        for _ in range(120):
            assert replica.poll() is None and worker.poll() is None
            try:
                if client.get(second + "/ready").is_success:
                    break
            except httpx.ConnectError:
                pass
            time.sleep(0.1)
        else:
            raise RuntimeError("Replica unavailable")

        def login(name):
            return {
                "Authorization": "Bearer "
                + client.post(
                    "/api/login/", json=dict(username=name, password=password)
                ).json()["token"]
            }

        headers = login("reader")
        other = login("other")
        suite = json.loads(Path("cases.json").read_text())
        for name, text in suite["documents"].items():
            r = client.post(
                "/api/documents/upload/",
                headers=other if name == "private.txt" else headers,
                files={"file": (name, text.encode())},
            )
            assert r.status_code == 202, r.text
            for _ in range(1200 if live else 80):
                status = (
                    client.get(
                        second + "/api/documents/%s/status/" % r.json()["id"],
                        headers=other if name == "private.txt" else headers,
                    )
                    .raise_for_status()
                    .json()["status"]
                )
                if status == "done":
                    break
                assert status != "failed"
                time.sleep(0.1)
            assert status == "done"
        recall = []
        correct = []
        grounded = []
        citations = []
        missing = []
        latency = []
        for q, doc, expected in suite["queries"]:
            vector = asyncio.run(query_vector(q)) if live else None
            t = time.perf_counter()
            hits = retrieve(owner.pk, q, vector, 3)
            assert all(c.document.owner_id == owner.pk for c in hits)
            latency.append(1000 * (time.perf_counter() - t))
            data = (
                client.post(
                    "/api/chat/",
                    headers=headers,
                    json=dict(
                        question=q, top_k=3, use_query_transform=False, evaluate=live
                    ),
                )
                .raise_for_status()
                .json()
            )
            if doc:
                recall.append(doc in [c.document.name for c in hits])
                correct.append(expected.casefold() in data["answer"].casefold())
                if live and data.get("evaluation_id"):
                    for _ in range(100):
                        score = (
                            client.get(
                                f"/api/evaluations/{data['evaluation_id']}/",
                                headers=headers,
                            )
                            .raise_for_status()
                            .json()
                        )
                        if score["state"] == "done":
                            break
                        if score["state"] == "dead":
                            raise RuntimeError("Judge failed")
                        time.sleep(1)
                    grounded.append(score["result"]["groundedness"])
                else:
                    grounded.append(
                        any(data["answer"].split(" [")[0] in c.text for c in hits)
                    )
                citations.append(
                    [c["document_name"] for c in data["citations"]] == [doc]
                )
            else:
                missing.append(
                    not data["citations"]
                    and data["answer"] == REFUSAL
                    and expected not in data["answer"]
                )

        if live:
            print(
                "LIVE",
                dict(
                    recall_at_3=statistics.mean(recall),
                    correct=statistics.mean(correct),
                    grounded=statistics.mean(grounded),
                    citations=statistics.mean(citations),
                    abstain=statistics.mean(missing),
                    retrieval_ms=statistics.mean(latency),
                ),
            )
            return

        def request(i):
            t = time.perf_counter()
            base = second if i % 2 else url
            if i % 4 == 0:
                r = client.get(base + "/api/documents/", headers=headers)
            else:
                q = suite["queries"][i % len(suite["queries"])][0]
                if i % 4 == 1:
                    q += f" (request {i})"
                r = client.post(
                    base + "/api/chat/",
                    headers=headers,
                    json=dict(question=q, top_k=3, use_query_transform=False),
                )
            return r.status_code, (time.perf_counter() - t) * 1000

        with ThreadPoolExecutor(4) as pool:
            t = time.perf_counter()
            values = list(pool.map(request, range(80)))
            elapsed = time.perf_counter() - t
        times = sorted(v for _, v in values)
        errors = sum(s != 200 for s, _ in values)
        print(
            "RESULT",
            dict(
                recall_at_3=statistics.mean(recall),
                correct=statistics.mean(correct),
                grounded=statistics.mean(grounded),
                citations=statistics.mean(citations),
                abstain=statistics.mean(missing),
                retrieval_ms=statistics.mean(latency),
                errors=errors,
                rps=80 / elapsed,
                p50=statistics.median(times),
                p95=times[75],
            ),
        )
        assert not errors and all(recall + correct + grounded + citations + missing)
        # Seed quota events, then cross the last RPM boundary on different processes.
        from api.models import Usage

        Usage.objects.bulk_create(
            [
                Usage(actor=str(owner.pk), model="http")
                for _ in range(
                    299
                    - Usage.objects.filter(
                        actor=str(owner.pk), model__startswith="http"
                    ).count()
                )
            ]
        )
        assert client.get("/api/documents/", headers=headers).status_code == 200
        assert (
            client.get(second + "/api/documents/", headers=headers).status_code == 429
        )
        assert client.post("/api/logout/", headers=headers).status_code == 204
        assert (
            client.get(second + "/api/documents/", headers=headers).status_code == 401
        )


if __name__ == "__main__":
    run()
