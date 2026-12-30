"""Short SQLAlchemy transactions. Async drivers serve FastAPI and the worker."""

import os
import certifi
from dotenv import load_dotenv
from sqlalchemy import URL, create_engine, event, text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool
from neon_config import parse_neon_url

load_dotenv()
env = os.getenv
sqlite = bool(env("LOCAL_SQLITE"))
if sqlite:
    url = URL.create("sqlite", database=env("LOCAL_SQLITE"))
    options = {"timeout": 15}
else:
    params = parse_neon_url(env("NEON_URL")) if env("NEON_URL") else {}
    url = URL.create(
        "postgresql+psycopg",
        username=params.get("user", env("POSTGRES_USER", "raguser")),
        password=params.get("password", env("POSTGRES_PASSWORD")),
        host=params.get("host", env("POSTGRES_HOST", "localhost")),
        port=int(params.get("port", env("POSTGRES_PORT", "5432"))),
        database=params.get("dbname", env("POSTGRES_DB", "ragdb")),
    )
    options = {
        "connect_timeout": 15,
        "sslmode": env("POSTGRES_SSLMODE", "prefer"),
    }
    if params:
        options.update(
            sslmode="verify-full",
            sslrootcert=certifi.where(),
            channel_binding=params.get("channel_binding", "prefer"),
        )

engine = create_engine(
    url, connect_args=options, poolclass=NullPool, hide_parameters=True
)
async_engine = create_async_engine(
    url.set(drivername="sqlite+aiosqlite") if sqlite else url,
    connect_args=options,
    hide_parameters=True,
    **(
        {"poolclass": NullPool}
        if sqlite or env("TEST_DATABASE")
        else {"pool_size": 4, "max_overflow": 4, "pool_pre_ping": True}
    ),
)

if sqlite:

    def configure(connection, record):
        connection.isolation_level = None
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    for target in (engine, async_engine.sync_engine):
        event.listen(target, "connect", configure)
        event.listen(
            target, "begin", lambda conn: conn.exec_driver_sql("BEGIN IMMEDIATE")
        )
else:
    # Neon transaction pooling rejects statement_timeout in the startup packet.
    # SET LOCAL also prevents the setting leaking to another pool client.
    def set_query_timeout(connection):
        connection.exec_driver_sql("SET LOCAL statement_timeout = '30s'")

    for target in (engine, async_engine.sync_engine):
        event.listen(target, "begin", set_query_timeout)

Session = sessionmaker(engine, expire_on_commit=False)
AsyncSession = async_sessionmaker(async_engine, expire_on_commit=False)


async def db(operation, *args, **kwargs):
    async with AsyncSession.begin() as session:
        return await session.run_sync(operation, *args, **kwargs)


def run_sync(operation, *args, **kwargs):
    with Session.begin() as session:
        return operation(session, *args, **kwargs)


def insert(session, entity, **values):
    row = entity(**values)
    session.add(row)
    session.flush()
    return row


def serialize(session):
    if not sqlite:
        session.execute(text("SELECT pg_advisory_xact_lock(548319)"))
