import asyncio, os, re, time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Annotated
import httpx
from database import async_engine, db, insert, serialize
from auth import authenticate, verify
from sqlalchemy import select, update, delete as remove, func
from fastapi import FastAPI, Request, Depends, UploadFile, Header, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field, ConfigDict
from starlette.exceptions import HTTPException
from models import Access, Document, DocumentChunk, Job, Usage, Memo, now
from controls import Fault, digest, limit, reserve, trace, log, enqueue
from pipeline import ask, OFFLINE, corpus
from telemetry import span
from admin_api import routes, is_admin
from models import User


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=150)
    password: str = Field(min_length=1, max_length=1024)


class Session(BaseModel):
    token: str
    expires: datetime
    admin: bool


class Chat(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=2000, pattern=r"^[^\x00]+$")
    top_k: int = Field(default=5, ge=1, le=20)
    evaluate: bool = False
    use_query_transform: bool = True


class Citation(BaseModel):
    index: int
    document_name: str
    page_number: int | None
    excerpt: str


class Answer(BaseModel):
    answer: str
    citations: list[Citation]
    sources_used: int
    evaluation_id: int | None = None


class Doc(BaseModel):
    id: int
    name: str
    created_at: datetime
    file_type: str
    status: str
    chunks_done: int
    chunks_total: int
    error_message: str
    chunk_count: int


class Evaluation(BaseModel):
    state: str
    result: dict[str, int] | None


@asynccontextmanager
async def lifespan(app):
    if not OFFLINE and not os.getenv("GEMINI_API_KEY"):
        raise RuntimeError("Missing GEMINI_API_KEY")
    app.state.slots = asyncio.Semaphore(limit("CHAT_CONCURRENCY", 6))
    async with httpx.AsyncClient(timeout=15) as client:
        app.state.client = client
        try:
            yield
        finally:
            await async_engine.dispose()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)


def failure(exc):
    body = {"error": exc.message}
    headers = {}
    if exc.delay:
        body["retry_after"] = exc.delay
        headers["Retry-After"] = str(exc.delay)
    return JSONResponse(body, exc.status, headers)


@app.exception_handler(Fault)
async def fault(request, e):
    return failure(e)


@app.exception_handler(RequestValidationError)
async def invalid(request, e):
    return failure(Fault(400, "Check the request fields and file."))


@app.exception_handler(HTTPException)
async def http_error(request, e):
    return failure(Fault(e.status_code, "Request unavailable."))


@app.middleware("http")
async def observe(request, call_next):
    with span("api") as item:
        response = await respond(request, call_next)
        item.set_attribute("http.response.status_code", response.status_code)
        item.set_attribute(
            "http.route", getattr(request.scope.get("route"), "path", "unknown")
        )
        return response


async def respond(request, call_next):
    start = time.monotonic()
    try:
        if request.method == "POST" and not request.headers.get("content-length"):
            raise Fault(411, "Content-Length required.")
        cap = 11 * 1024**2 if request.url.path == "/api/documents/upload/" else 32000
        if int(request.headers.get("content-length", 0)) > cap:
            raise Fault(413, "Request too large.")
        response = await call_next(request)
    except Fault as exc:
        response = failure(exc)
    except Exception as exc:
        log("exception", kind=type(exc).__name__)
        response = failure(
            Fault(500, "Request failed. Contact support with the request ID.")
        )
    ms = int(1000 * (time.monotonic() - start))
    if os.getenv("RENDER_GIT_COMMIT"):
        response.headers["X-Release"] = os.environ["RENDER_GIT_COMMIT"][:12]
    response.headers.update(
        {
            "X-Request-ID": trace.get(),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        }
    )
    log(
        "request",
        route=getattr(request.scope.get("route"), "path", "unknown"),
        ms=ms,
        status=response.status_code,
    )
    if hasattr(request.state, "usage"):
        await db(
            lambda s: s.execute(
                update(Usage)
                .where(Usage.id == request.state.usage)
                .values(ms=ms, outcome=str(response.status_code))
            )
        )
    return response


@app.post("/api/login/")
async def login(body: Login, request: Request) -> Session:
    ip = request.client.host if request.client else "internal"
    if os.getenv("TRUST_NGINX") == "1":
        ip = request.headers.get("x-real-ip", ip)
    return Session(**await authenticate(body, ip), admin=is_admin(body.username))


async def identity(request: Request):
    token = request.headers.get("Authorization", "").removeprefix("Bearer ")
    session = await db(verify, token)
    request.state.session = session.digest
    if request.url.path != "/api/logout/":
        request.state.usage = (await db(reserve, session.owner_id)).id
    return session.owner_id


Owner = Annotated[int, Depends(identity)]


async def admin(uid: Owner):
    username = await db(
        lambda s: s.scalar(
            select(User.username).where(User.id == uid, User.is_active.is_(True))
        )
    )
    if not is_admin(username):
        raise Fault(403, "Administrator access required.")
    return uid


app.include_router(routes(admin))
Key = Annotated[
    str | None, Header(alias="Idempotency-Key", min_length=1, max_length=128)
]


@app.post("/api/logout/", status_code=204)
async def logout(request: Request, uid: Owner):
    await db(
        lambda s: s.execute(
            remove(Access).where(Access.digest == request.state.session)
        )
    )
    return Response(status_code=204)


def docs(uid):
    chunks = (
        select(func.count(DocumentChunk.id))
        .where(DocumentChunk.document_id == Document.id)
        .scalar_subquery()
    )
    return (
        select(Document, chunks)
        .where(Document.owner_id == uid)
        .order_by(Document.created_at.desc())
    )


def describe(row):
    if not row:
        raise Fault(404, "Document not found.")
    doc, count = row
    return Doc(
        **{
            f: getattr(doc, f)
            for f in Doc.model_fields
            if f not in {"error_message", "chunk_count"}
        },
        chunk_count=count,
        error_message="Processing failed. Upload again."
        if doc.status == "failed"
        else "",
    )


@app.get("/api/documents/")
async def documents(uid: Owner) -> list[Doc]:
    return await db(lambda s: [describe(row) for row in s.execute(docs(uid))])


@app.get("/api/documents/{pk}/status/")
async def status(uid: Owner, pk: int) -> Doc:
    return await db(
        lambda s: describe(s.execute(docs(uid).where(Document.id == pk)).first())
    )


def delete_document(s, uid, pk):
    doc = s.scalar(select(Document).filter_by(id=pk, owner_id=uid).with_for_update())
    if not doc:
        raise Fault(404, "Document not found.")
    # Legacy foreign keys have no database-side cascade.
    s.execute(remove(Job).where(Job.document_id == pk))
    s.execute(remove(DocumentChunk).where(DocumentChunk.document_id == pk))
    s.delete(doc)


@app.delete("/api/documents/{pk}/", status_code=204)
async def delete(uid: Owner, pk: int):
    await db(delete_document, uid, pk)
    return Response(status_code=204)


def upload(s, uid, name, data, key):
    import hashlib

    serialize(s)
    fp = digest(name, hashlib.sha256(data).hexdigest())
    pk = digest(uid, "upload", key or fp)
    old = s.scalar(select(Memo).where(Memo.key == pk, Memo.expires > now()))
    if old:
        doc = s.execute(docs(uid).where(Document.id == old.answer["id"])).first()
        if old.fingerprint != fp or (key and not doc):
            raise Fault(409, "Use a new upload key.")
        if doc and (key or doc[0].status != "failed"):
            return describe(doc)
    doc = insert(s, Document, owner_id=uid, name=name, file_type=name[-3:].lower())
    enqueue(s, uid, data, doc)
    s.merge(
        Memo(
            key=pk,
            scope=digest(uid),
            fingerprint=fp,
            expires=now() + timedelta(days=1),
            answer={"id": doc.id},
        )
    )
    return describe((doc, 0))


@app.post("/api/documents/upload/", status_code=202)
async def receive(uid: Owner, file: UploadFile, key: Key = None) -> Doc:
    name = file.filename or ""
    if not re.fullmatch(r"[^/\\\x00-\x1f]{1,240}\.(pdf|txt)", name, re.I):
        raise Fault(400, "Select a PDF or UTF-8 TXT file.")
    data = await file.read(10 * 1024**2 + 1)
    if len(data) > 10 * 1024**2:
        raise Fault(413, "Maximum file size is 10 MiB.")
    if not data:
        raise Fault(400, "File is empty.")
    if name.lower().endswith(".pdf"):
        if not data.startswith(b"%PDF-") or b"%%EOF" not in data[-2048:]:
            raise Fault(400, "Invalid PDF.")
    else:
        try:
            if b"\0" in data or not data.decode("utf-8-sig").strip():
                raise ValueError
        except ValueError:
            raise Fault(400, "Expected UTF-8 text.")
    return await db(upload, uid, name, data, key)


@app.post("/api/chat/", response_model_exclude_none=True)
async def chat(
    body: Chat, uid: Owner, request: Request, response: Response, key: Key = None
) -> Answer:
    if body.evaluate and OFFLINE:
        raise Fault(503, "Judge unavailable in extractive mode.")
    if app.state.slots.locked():
        raise Fault(503, "All chat slots busy.", 3)
    async with app.state.slots:
        try:
            async with asyncio.timeout(90):
                result, mode = await ask(app.state.client, uid, body, key)
        except TimeoutError:
            raise Fault(504, "Answer timed out.", 5)
    response.headers["X-Cache"] = mode
    await db(
        lambda s: s.execute(
            update(Usage)
            .where(Usage.id == request.state.usage)
            .values(model="http_" + mode)
        )
    )
    return Answer(**result)


@app.get("/api/evaluations/{pk}/")
async def evaluation(uid: Owner, pk: int) -> Evaluation:
    job = await db(
        lambda s: s.scalar(select(Job).filter_by(id=pk, owner_id=uid, document_id=None))
    )
    if not job or job.scope != await db(corpus, uid):
        raise Fault(404, "Evaluation unavailable.")
    return Evaluation(
        state=job.state, result=job.result if job.state == "done" else None
    )


@app.get("/health")
async def health() -> dict[str, bool]:
    return {"alive": True}


@app.get("/ready")
async def ready() -> dict[str, bool]:
    try:
        await db(lambda s: s.scalar(select(Job.id).limit(1)))
    except Exception:
        raise Fault(503, "Storage unavailable.")
    return {"ready": True}


def metrics(s):
    count, due = s.execute(
        select(func.count(Job.id), func.min(Job.due)).where(
            Job.state.in_(["running", "queued"])
        )
    ).one()
    dead = s.scalar(select(func.count(Job.id)).where(Job.state == "dead"))
    lines = [
        f"rag_queue {count}",
        f"rag_dead {dead}",
        f"rag_lag_seconds {max(0, (now() - (due or now())).total_seconds())}",
    ]
    query = select(
        Usage.model,
        Usage.outcome,
        func.count(Usage.id).label("calls"),
        func.sum(Usage.tokens).label("tokens_used"),
        func.sum(Usage.cost).label("usd"),
        func.sum(Usage.ms).label("latency_ms"),
    ).group_by(Usage.model, Usage.outcome)
    for row in s.execute(query).mappings():
        labels = 'model="' + row["model"] + '",outcome="' + row["outcome"] + '"'
        for k in ("calls", "tokens_used", "usd", "latency_ms"):
            lines.append(f"rag_{k}{{{labels}}} {row[k]}")
    return "\n".join(lines) + "\n"


@app.get("/metrics")
async def report(uid: int = Depends(admin)):
    return PlainTextResponse(await db(metrics))
