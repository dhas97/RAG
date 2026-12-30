"""Single-process demo deployment. Use only with a dedicated empty database."""

import asyncio
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path

import uvicorn
from fastapi.staticfiles import StaticFiles

os.environ.setdefault("EXTRACTIVE_ONLY", "1")
os.environ.setdefault("ADMIN_USERNAME", "reader")
from main import app, lifespan, log, db
from worker import cleanup, run_one
from database import run_sync
from sqlalchemy import select
from auth import create_user
from models import User
from upgrade import migrate


def provision():
    migrate()
    password = os.environ.pop("FIRST_PASSWORD", "")
    if not run_sync(lambda s: s.scalar(select(User.id).limit(1))):
        if len(password) < 16:
            raise RuntimeError("Choose FIRST_PASSWORD of at least 16 characters")
        create_user(username="reader", password=password)


async def drain(client, wake):
    cleanup_at = 0
    while True:
        await wake.wait()
        wake.clear()
        try:
            loop = asyncio.get_running_loop()
            if loop.time() > cleanup_at:
                await db(cleanup)
                cleanup_at = loop.time() + 600
            while await run_one(client):
                pass
        except Exception as exc:
            log("worker_error", kind=type(exc).__name__)
            await asyncio.sleep(5)


@asynccontextmanager
async def demo_lifespan(application):
    async with lifespan(application):
        application.state.wake = asyncio.Event()
        application.state.wake.set()
        task = asyncio.create_task(
            drain(application.state.client, application.state.wake)
        )
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


@app.middleware("http")
async def signal_worker(request, call_next):
    response = await call_next(request)
    if response.status_code in (200, 202) and request.url.path.startswith(
        ("/api/documents/", "/api/chat/", "/api/evaluations/")
    ):
        app.state.wake.set()
    return response


app.router.lifespan_context = demo_lifespan
app.mount(
    "/",
    StaticFiles(
        directory=Path("dist") if Path("dist").exists() else Path("../frontend/dist"),
        html=True,
    ),
)

if __name__ == "__main__":
    if not os.getenv("NEON_URL") or os.getenv("LOCAL_SQLITE"):
        raise RuntimeError("Set NEON_URL to the direct database connection URL")
    provision()
    uvicorn.run(
        app, host="0.0.0.0", port=int(os.getenv("PORT", "10000")), access_log=False
    )
