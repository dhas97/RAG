import bootstrap  # noqa: F401
import asyncio, os, re, secrets, time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Annotated
import httpx
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Count, Sum, Min
from django.utils.timezone import now
from fastapi import FastAPI, Request, Depends, UploadFile, Header, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field, ConfigDict
from starlette.exceptions import HTTPException
from api.models import Access, Document, Job, Usage, Memo
from controls import Fault, digest, limit, reserve, trace, log, serialize, enqueue
from pipeline import ask, OFFLINE, corpus
from provider import db
from telemetry import span


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=150)
    password: str = Field(min_length=1, max_length=1024)


class Session(BaseModel):
    token: str
    expires: datetime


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
        yield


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
    response.headers.update({"X-Request-ID": trace.get(), "Cache-Control": "no-store"})
    log(
        "request",
        route=getattr(request.scope.get("route"), "path", "unknown"),
        ms=ms,
        status=response.status_code,
    )
    if hasattr(request.state, "usage"):
        await db(
            Usage.objects.filter(pk=request.state.usage).update,
            ms=ms,
            outcome=str(response.status_code),
            tokens=0,
        )
    return response


def authenticate(body, ip):
    reserve(digest(ip), "login")
    reserve(digest(body.username), "login")
    user = User.objects.filter(username=body.username).first()
    if not user:
        User().set_password(body.password)
    if not user or not user.check_password(body.password) or not user.is_active:
        raise Fault(401, "Invalid username or password.")
    token = secrets.token_urlsafe(40)
    expires = now() + timedelta(seconds=limit("SESSION_SECONDS", 3600))
    Access.objects.create(
        digest=digest(token),
        owner=user,
        stamp=user.get_session_auth_hash(),
        expires=expires,
    )
    return Session(token=token, expires=expires)


@app.post("/api/login/")
async def login(body: Login, request: Request) -> Session:
    ip = request.client.host if request.client else "internal"
    if os.getenv("TRUST_NGINX") == "1":
        ip = request.headers.get("x-real-ip", ip)
    return await db(authenticate, body, ip)


def verify(token):
    row = (
        Access.objects.select_related("owner")
        .filter(pk=digest(token), expires__gt=now(), owner__is_active=True)
        .first()
    )
    if not row or not secrets.compare_digest(
        row.owner.get_session_auth_hash(), row.stamp
    ):
        raise Fault(401, "Session expired. Sign in again.")
    return row


async def identity(request: Request):
    token = request.headers.get("Authorization", "").removeprefix("Bearer ")
    session = await db(verify, token)
    request.state.session = session.pk
    if request.url.path != "/api/logout/":
        request.state.usage = (await db(reserve, session.owner_id)).pk
    return session.owner_id


Owner = Annotated[int, Depends(identity)]
Key = Annotated[
    str | None, Header(alias="Idempotency-Key", min_length=1, max_length=128)
]


@app.post("/api/logout/", status_code=204)
async def logout(request: Request, uid: Owner):
    await db(Access.objects.filter(pk=request.state.session).delete)
    return Response(status_code=204)


def docs(uid):
    return (
        Document.objects.filter(owner_id=uid)
        .annotate(chunk_count=Count("chunks"))
        .order_by("-created_at")
    )


def describe(doc):
    if not doc:
        raise Fault(404, "Document not found.")
    return Doc(
        **{f: getattr(doc, f) for f in Doc.model_fields if f != "error_message"},
        error_message="Processing failed. Upload again."
        if doc.status == "failed"
        else "",
    )


@app.get("/api/documents/")
async def documents(uid: Owner) -> list[Doc]:
    return await db(lambda: [describe(d) for d in docs(uid)])


@app.get("/api/documents/{pk}/status/")
async def status(uid: Owner, pk: int) -> Doc:
    return await db(lambda: describe(docs(uid).filter(pk=pk).first()))


@app.delete("/api/documents/{pk}/", status_code=204)
async def delete(uid: Owner, pk: int):
    count, _ = await db(Document.objects.filter(owner_id=uid, pk=pk).delete)
    if not count:
        raise Fault(404, "Document not found.")
    return Response(status_code=204)


@transaction.atomic
def upload(uid, name, data, key):
    import hashlib

    serialize()
    fp = digest(name, hashlib.sha256(data).hexdigest())
    pk = digest(uid, "upload", key or fp)
    old = Memo.objects.filter(pk=pk, expires__gt=now()).first()
    if old:
        doc = docs(uid).filter(pk=old.answer["id"]).first()
        if old.fingerprint != fp or (key and not doc):
            raise Fault(409, "Use a new upload key.")
        if doc and (key or doc.status != "failed"):
            return describe(doc)
    doc = Document.objects.create(owner_id=uid, name=name, file_type=name[-3:].lower())
    enqueue(uid, data, doc)
    Memo.objects.update_or_create(
        pk=pk,
        defaults=dict(
            scope=digest(uid),
            fingerprint=fp,
            expires=now() + timedelta(days=1),
            answer={"id": doc.pk},
        ),
    )
    return describe(docs(uid).get(pk=doc.pk))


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
    await db(Usage.objects.filter(pk=request.state.usage).update, model="http_" + mode)
    return Answer(**result)


@app.get("/api/evaluations/{pk}/")
async def evaluation(uid: Owner, pk: int) -> Evaluation:
    job = await db(Job.objects.filter(pk=pk, owner_id=uid, document=None).first)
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
        await db(Job.objects.exists)
    except Exception:
        raise Fault(503, "Storage unavailable.")
    return {"ready": True}


def metrics():
    active = Job.objects.filter(state__in=["running", "queued"])
    due = active.aggregate(old=Min("due"))["old"] or now()
    lines = [
        f"rag_queue {active.count()}",
        f"rag_dead {Job.objects.filter(state='dead').count()}",
        f"rag_lag_seconds {max(0, (now() - due).total_seconds())}",
    ]
    for row in Usage.objects.values("model", "outcome").annotate(
        calls=Count("id"),
        tokens_used=Sum("tokens"),
        usd=Sum("cost"),
        latency_ms=Sum("ms"),
    ):
        labels = 'model="' + row["model"] + '",outcome="' + row["outcome"] + '"'
        for k in ("calls", "tokens_used", "usd", "latency_ms"):
            lines.append(f"rag_{k}{{{labels}}} {row[k]}")
    return "\n".join(lines) + "\n"


@app.get("/metrics")
async def report():
    return PlainTextResponse(await db(metrics))
