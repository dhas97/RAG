import hashlib, json, os
from contextvars import ContextVar
from datetime import timedelta
from sqlalchemy import select, func
from database import insert, serialize
from models import Usage, Memo, Job, now

trace = ContextVar("trace", default="")


def log(event, **fields):
    print(json.dumps(dict(event=event, trace=trace.get(), **fields)), flush=True)


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def limit(name, default):
    return int(os.getenv(name, default))


class Fault(Exception):
    def __init__(self, status, message, delay=0):
        self.status, self.message, self.delay = status, message, delay
        super().__init__(message)


def reserve(s, actor, model="http", tokens=0, cost=0):
    serialize(s)
    actor = str(actor)
    recent = Usage.at > now() - timedelta(seconds=60)
    if model in ("http", "login"):
        bound = limit("LOGIN_RPM", 10) if model == "login" else limit("USER_RPM", 90)
        if (
            s.scalar(
                select(func.count())
                .select_from(Usage)
                .where(recent, Usage.model.startswith(model), Usage.actor == actor)
            )
            >= bound
        ):
            raise Fault(429, "Request limit reached. Retry in a minute.", 60)
    else:
        last = s.scalars(
            select(Usage.outcome)
            .where(
                Usage.at > now() - timedelta(seconds=30),
                Usage.model == model,
                Usage.outcome != "reserved",
            )
            .order_by(Usage.id.desc())
            .limit(4)
        ).all()
        if last == ["failure"] * 4:
            raise Fault(503, "Provider temporarily unavailable.", 30)
        query = select(func.count(Usage.id), func.sum(Usage.tokens)).where(
            recent, ~Usage.model.startswith("http"), Usage.model != "login"
        )
        for prefix, group in [
            ("USER", query.where(Usage.actor == actor)),
            ("PROVIDER", query),
        ]:
            n, total = s.execute(group).one()
            if n >= limit(prefix + "_MODEL_RPM", 90) or (total or 0) + tokens > limit(
                prefix + "_TPM", 200000
            ):
                raise Fault(429, "Model capacity reached. Retry in a minute.", 60)
        cap = float(os.getenv("DAILY_USD", "0"))
        if cap:
            start = now().replace(hour=0, minute=0, second=0, microsecond=0)
            spent = s.scalar(
                select(func.sum(Usage.cost)).where(
                    Usage.actor == actor, Usage.at >= start
                )
            )
            if (spent or 0) + cost > cap:
                raise Fault(429, "Daily budget reached. Retry tomorrow UTC.", 86400)
    return insert(s, Usage, actor=actor, model=model, tokens=tokens, cost=cost)


def enqueue(s, owner, data, doc=None, scope=""):
    from telemetry import carrier

    serialize(s)
    active = select(func.count(Job.id)).where(Job.state.in_(["queued", "running"]))
    if s.scalar(active) >= limit("QUEUE_SIZE", 100) or s.scalar(
        active.where(Job.owner_id == owner)
    ) >= limit("USER_QUEUE", 8):
        raise Fault(503, "Queue full. Retry shortly.", 30)
    return insert(
        s,
        Job,
        owner_id=owner,
        payload=data,
        document_id=doc.id if doc else None,
        scope=scope,
        trace=carrier(),
        due=now(),
    )


def claim(s, key, scope, fingerprint, ttl=300):
    serialize(s)
    row = s.get(Memo, key)
    if row and row.expires > now():
        if row.fingerprint != fingerprint or row.scope != scope:
            raise Fault(409, "Request changed. Start a new request.")
        if row.answer is None:
            raise Fault(409, "Request in progress.", 3)
        return row.answer
    s.merge(
        Memo(
            key=key,
            scope=scope,
            fingerprint=fingerprint,
            answer=None,
            vector=None,
            expires=now() + timedelta(seconds=ttl),
        )
    )
