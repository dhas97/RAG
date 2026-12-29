import hashlib, json, os
from contextvars import ContextVar
from datetime import timedelta
from django.db import connection, transaction
from django.db.models import Sum, Count
from django.utils.timezone import now
from api.models import Usage, Memo, Job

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


def serialize():
    # Transaction-scoped, shared by every replica. SQLite local transactions are immediate.
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(548319)")


@transaction.atomic
def reserve(actor, model="http", tokens=0, cost=0):
    serialize()
    actor = str(actor)
    recent = Usage.objects.filter(at__gt=now() - timedelta(seconds=60))
    if model in ("http", "login"):
        group = recent.filter(model__startswith=model, actor=actor)
        bound = limit("LOGIN_RPM", 10) if model == "login" else limit("USER_RPM", 90)
        if group.count() >= bound:
            raise Fault(429, "Request limit reached. Retry in a minute.", 60)
    else:
        recent = recent.exclude(model__startswith="http").exclude(model="login")
        last = list(
            recent.filter(model=model, at__gt=now() - timedelta(seconds=30))
            .exclude(outcome="reserved")
            .order_by("-id")
            .values_list("outcome", flat=True)[:4]
        )
        if last == ["failure"] * 4:
            raise Fault(503, "Provider temporarily unavailable.", 30)
        for prefix, group in [
            ("USER", recent.filter(actor=actor)),
            ("PROVIDER", recent),
        ]:
            totals = group.aggregate(n=Count("id"), t=Sum("tokens"))
            if totals["n"] >= limit(prefix + "_MODEL_RPM", 90) or (
                totals["t"] or 0
            ) + tokens > limit(prefix + "_TPM", 200000):
                raise Fault(429, "Model capacity reached. Retry in a minute.", 60)
        cap = float(os.getenv("DAILY_USD", "0"))
        if (
            cap
            and (
                Usage.objects.filter(actor=actor, at__date=now().date()).aggregate(
                    s=Sum("cost")
                )["s"]
                or 0
            )
            + cost
            > cap
        ):
            raise Fault(429, "Daily budget reached. Retry tomorrow UTC.", 86400)
    return Usage.objects.create(actor=actor, model=model, tokens=tokens, cost=cost)


@transaction.atomic
def enqueue(owner, data, doc=None, scope=""):
    from telemetry import carrier

    serialize()
    active = Job.objects.filter(state__in=["queued", "running"])
    if active.count() >= limit("QUEUE_SIZE", 100) or active.filter(
        owner=owner
    ).count() >= limit("USER_QUEUE", 8):
        raise Fault(503, "Queue full. Retry shortly.", 30)
    return Job.objects.create(
        owner_id=owner,
        payload=data,
        document=doc,
        scope=scope,
        trace=carrier(),
        due=now(),
    )


@transaction.atomic
def claim(key, scope, fingerprint, ttl=300):
    serialize()
    row = Memo.objects.filter(pk=key).first()
    if row and row.expires > now():
        if row.fingerprint != fingerprint or row.scope != scope:
            raise Fault(409, "Request changed. Start a new request.")
        if row.answer is None:
            raise Fault(409, "Request in progress.", 3)
        return row.answer
    Memo.objects.update_or_create(
        key=key,
        defaults=dict(
            scope=scope,
            fingerprint=fingerprint,
            answer=None,
            vector=None,
            expires=now() + timedelta(seconds=ttl),
        ),
    )
