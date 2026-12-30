"""Account creation, legacy PBKDF2 verification and revocable bearer sessions."""

import base64, hashlib, hmac, os, secrets, asyncio
from datetime import timedelta
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError
from sqlalchemy import select
from database import db, insert, run_sync
from models import Access, User, now
from controls import digest, Fault, reserve, limit

hasher = PasswordHasher(memory_cost=32768, time_cost=3, parallelism=1)
SECRET = os.environ["SECRET_KEY"]
if len(SECRET) < 32:
    raise RuntimeError("Set a random SECRET_KEY of at least 32 characters")
# Preserve the session stamp used by existing bearer tokens until expiry.
STAMP_KEY = hashlib.sha256(
    (
        "django.contrib.auth.models.AbstractBaseUser.get_session_auth_hash" + SECRET
    ).encode()
).digest()


def stamp(encoded):
    return hmac.digest(STAMP_KEY, encoded.encode(), "sha256").hex()


def create_user(username, password):
    if not username.strip() or len(username) > 150 or not 16 <= len(password) <= 1024:
        raise ValueError("Provide a username and a password of 16 to 1024 characters")
    return run_sync(insert, User, username=username, password=hasher.hash(password))


def check_password(encoded, password):
    try:
        if encoded.startswith("pbkdf2_sha256$"):
            _, iterations, salt, expected = encoded.split("$")
            actual = hashlib.pbkdf2_hmac(
                "sha256", password.encode(), salt.encode(), int(iterations)
            )
            return hmac.compare_digest(base64.b64encode(actual).decode(), expected)
        if encoded.startswith("$argon2id$"):
            return hasher.verify(encoded, password)
        hasher.hash(password)
    except (ValueError, OverflowError, VerificationError, InvalidHashError):
        pass
    return False


def issue(s, user, token, expires):
    current = s.get(User, user.id)
    if not current or not current.is_active or current.password != user.password:
        raise Fault(401, "Invalid username or password.")
    insert(
        s,
        Access,
        digest=digest(token),
        owner_id=user.id,
        stamp=stamp(user.password),
        expires=expires,
    )


async def authenticate(body, ip):
    await db(reserve, digest(ip), "login")
    await db(reserve, digest(body.username), "login")
    user = await db(lambda s: s.scalar(select(User).filter_by(username=body.username)))
    valid = await asyncio.to_thread(
        check_password, user.password if user else "", body.password
    )
    if not valid or not user or not user.is_active:
        raise Fault(401, "Invalid username or password.")
    token = secrets.token_urlsafe(40)
    expires = now() + timedelta(seconds=limit("SESSION_SECONDS", 3600))
    await db(issue, user, token, expires)
    return {"token": token, "expires": expires}


def verify(s, token):
    row = s.execute(
        select(Access, User.password)
        .join(User)
        .where(
            Access.digest == digest(token),
            Access.expires > now(),
            User.is_active.is_(True),
        )
    ).first()
    if not row or not hmac.compare_digest(stamp(row[1]), row[0].stamp):
        raise Fault(401, "Session expired. Sign in again.")
    return row[0]
