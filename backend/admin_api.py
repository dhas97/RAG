"""Private operational aggregates and single-use registration links."""

import asyncio
import os
import secrets
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from auth import hasher
from controls import Fault, digest, limit, reserve
from database import db, insert, serialize
from models import Invitation, Job, Usage, User, now


def is_admin(username):
    return bool(username and username == os.getenv("ADMIN_USERNAME"))


class Registration(BaseModel):
    username: str = Field(pattern=r"^[a-zA-Z0-9_.-]{3,64}$")
    password: str = Field(min_length=16, max_length=128)
    invite: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


class Link(BaseModel):
    id: int
    expires: datetime
    token: str


class Pending(BaseModel):
    id: int
    expires: datetime


def active():
    return select(Invitation).where(
        Invitation.redeemed.is_(None),
        Invitation.revoked.is_(None),
        Invitation.expires > now(),
    )


def issue_invite(s, uid):
    serialize(s)
    if s.scalar(select(func.count()).select_from(active().subquery())) >= 10:
        raise Fault(409, "Revoke an unused invitation first. Ten are already active.")
    if s.scalar(select(func.count(User.id))) >= limit("MAX_USERS", 10):
        raise Fault(409, "The workspace has reached its user limit.")
    token = secrets.token_urlsafe(32)
    row = insert(
        s,
        Invitation,
        issuer_id=uid,
        digest=digest(token),
        expires=now() + timedelta(hours=24),
    )
    return Link(id=row.id, token=token, expires=row.expires)


def available(s, token):
    return s.scalar(
        active()
        .join(User, User.id == Invitation.issuer_id)
        .where(
            Invitation.digest == digest(token),
            User.is_active.is_(True),
            User.username == os.getenv("ADMIN_USERNAME"),
        )
    )


def redeem(s, form, encoded):
    serialize(s)
    row = available(s, form.invite)
    if not row:
        raise Fault(400, "This invitation is invalid, expired or already used.")
    if s.scalar(select(func.count(User.id))) >= limit("MAX_USERS", 10):
        raise Fault(409, "The workspace has reached its user limit.")
    if is_admin(form.username) or s.scalar(
        select(User.id).where(func.lower(User.username) == form.username.lower())
    ):
        raise Fault(409, "Choose a different username.")
    row.redeemed = now()
    insert(s, User, username=form.username, password=encoded)


def revoke(s, uid, pk):
    serialize(s)
    row = s.scalar(active().filter_by(id=pk, issuer_id=uid))
    if not row:
        raise Fault(404, "Invitation is no longer available.")
    row.revoked = now()


def overview(s):
    start = now() - timedelta(hours=24)
    rows = s.execute(
        select(
            Usage.model,
            Usage.outcome,
            func.count(),
            func.sum(Usage.ms),
            func.sum(Usage.tokens),
            func.sum(Usage.cost),
        )
        .where(Usage.at >= start)
        .group_by(Usage.model, Usage.outcome)
    )
    requests = errors = ms = hits = chats = 0
    providers = {}
    for model, outcome, n, duration, tokens, cost in rows:
        if model.startswith("http"):
            if outcome == "reserved":
                continue
            requests += n
            ms += duration
            errors += n if outcome.startswith(("4", "5")) else 0
            if model.startswith("http_"):
                chats += n
            if model in ("http_exact", "http_semantic"):
                hits += n
        elif model != "login":
            p = providers.setdefault(
                model, dict(calls=0, failures=0, limited=0, tokens=0, usd=0)
            )
            p["calls"] += n
            p["failures"] += n if outcome == "failure" else 0
            p["limited"] += n if outcome == "limited" else 0
            p["tokens"] += tokens
            p["usd"] += cost
    jobs = dict(s.execute(select(Job.state, func.count()).group_by(Job.state)).all())
    lag = s.scalar(select(func.min(Job.due)).where(Job.state == "queued"))
    scores = {k: 0 for k in ("correctness", "groundedness", "citations")}
    n = 0
    for result in s.scalars(
        select(Job.result).where(
            Job.document_id.is_(None), Job.state == "done", Job.due >= start
        )
    ):
        if result and scores.keys() <= result.keys():
            n += 1
            for k in scores:
                scores[k] += result[k]
    return dict(
        requests=requests,
        errors=errors,
        mean_ms=round(ms / requests) if requests else None,
        chats=chats,
        hits=hits,
        providers=providers,
        jobs=jobs,
        lag=max(0, int((now() - lag).total_seconds())) if lag else 0,
        judged=n,
        scores=scores,
    )


def routes(admin):
    router = APIRouter(prefix="/api")

    @router.post("/register/", status_code=201)
    async def register(form: Registration, request: Request):
        ip = request.client.host if request.client else "internal"
        if os.getenv("TRUST_NGINX") == "1":
            ip = request.headers.get("x-real-ip", ip)
        await db(reserve, digest("invite", ip), "login")
        if not await db(available, form.invite):
            raise Fault(400, "This invitation is invalid, expired or already used.")
        encoded = await asyncio.to_thread(hasher.hash, form.password)
        try:
            await db(redeem, form, encoded)
        except IntegrityError:
            raise Fault(409, "Choose a different username.") from None
        return {"created": True}

    @router.get("/admin/dashboard/")
    async def dashboard(uid: int = Depends(admin)) -> dict:
        return await db(overview)

    @router.post("/admin/invites/", status_code=201)
    async def invite(uid: int = Depends(admin)) -> Link:
        return await db(issue_invite, uid)

    @router.get("/admin/invites/")
    async def invitations(uid: int = Depends(admin)) -> list[Pending]:
        return await db(
            lambda s: [
                Pending(id=i.id, expires=i.expires)
                for i in s.scalars(
                    active().filter_by(issuer_id=uid).order_by(Invitation.id.desc())
                )
            ]
        )

    @router.delete("/admin/invites/{pk}/", status_code=204)
    async def cancel(pk: int, uid: int = Depends(admin)):
        await db(revoke, uid, pk)

    return router
