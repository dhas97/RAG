"""Adopt a complete 0004 deployment without rewriting its tables."""

import sqlalchemy as sa
from alembic import op
from models import Base

revision = "001_baseline"
down_revision = None


def upgrade():
    connection = op.get_bind()
    inspector = sa.inspect(connection)
    existing = set(inspector.get_table_names())
    tables = {
        "api_job",
        "api_access",
        "api_document",
        "api_documentchunk",
        "api_usage",
        "api_memo",
        "auth_user",
    }
    baseline = [t for t in Base.metadata.sorted_tables if t.name in tables]
    if existing & tables:
        for table in baseline:
            if table.name not in existing or not set(table.columns.keys()) <= {
                c["name"] for c in inspector.get_columns(table.name)
            }:
                raise RuntimeError(
                    f"Incomplete legacy schema at {table.name}. Upgrade to release 36ba49b first."
                )
        if connection.dialect.name == "postgresql":
            vector = connection.scalar(
                sa.text(
                    "SELECT format_type(atttypid,atttypmod) FROM pg_attribute WHERE attrelid='api_documentchunk'::regclass AND attname='embedding'"
                )
            )
            if vector != "vector(768)":
                raise RuntimeError("Expected vector(768). No legacy data was modified.")
        return
    if connection.dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    Base.metadata.create_all(connection, tables=baseline)


def downgrade():
    raise RuntimeError(
        "Baseline tables may predate Alembic. Restore the snapshot for rollback."
    )
