import os, secrets, time
import sys
import httpx
from unittest.mock import patch
from fastapi.testclient import TestClient

mocked = "--mock-gemini" in sys.argv
os.environ.update(
    EXTRACTIVE_ONLY="0" if mocked else "1",
    GEMINI_API_KEY="test-only",
    LOCAL_SQLITE="demo-" + secrets.token_hex(6) + ".sqlite3",
    SECRET_KEY=secrets.token_hex(32),
    FIRST_PASSWORD=secrets.token_hex(16),
)
password = os.environ["FIRST_PASSWORD"]
import free

from database import sqlite

assert sqlite
free.provision()
free.provision()
calls = []


async def fake_post(self, url, **kwargs):
    calls.append(url.split(":")[-1])
    if url.endswith(":embedContent"):
        body = {"embedding": {"values": [1.0] + [0.0] * 767}}
    else:
        body = {"candidates": [{"content": {"parts": [{"text": "Friday [1]"}]}}]}
    return httpx.Response(200, json=body, request=httpx.Request("POST", url))


with patch.object(httpx.AsyncClient, "post", fake_post), TestClient(free.app) as client:
    assert client.get("/").is_success
    token = client.post(
        "/api/login/", json={"username": "reader", "password": password}
    ).json()["token"]
    client.headers["Authorization"] = "Bearer " + token
    assert (
        client.post(
            "/api/documents/upload/",
            files={"file": ("test.txt", b"Orchid closes Friday.")},
        ).status_code
        == 202
    )
    for _ in range(40):
        if client.get("/api/documents/").json()[0]["status"] == "done":
            break
        time.sleep(0.25)
    assert (
        "Friday"
        in client.post(
            "/api/chat/", json={"question": "Orchid?", "use_query_transform": False}
        ).json()["answer"]
    )
    assert calls == (
        ["embedContent", "embedContent", "generateContent"] if mocked else []
    )
    print("Free demo smoke passed")
