import bootstrap  # noqa: F401

"""Provision a dedicated Compose database. Refuse the destructive legacy 0001 upgrade."""
import os
from django.core.management import call_command
from django.db import connection, transaction
from django.db.migrations.recorder import MigrationRecorder

history = MigrationRecorder(connection).applied_migrations()
if ("api", "0001_initial") in history and ("api", "0002_advanced_rag") not in history:
    raise SystemExit(
        "Legacy JSON vectors detected. Export and plan re-embedding before migration."
    )
call_command("migrate", interactive=False)
with transaction.atomic(), connection.cursor() as cursor:
    cursor.execute("SELECT 1 FROM pg_roles WHERE rolname='folio_runtime'")
    if not cursor.fetchone():
        cursor.execute(
            "CREATE ROLE folio_runtime LOGIN PASSWORD %s",
            [os.environ["RUNTIME_PASSWORD"]],
        )
    cursor.execute("GRANT USAGE ON SCHEMA public TO folio_runtime")
    cursor.execute("GRANT SELECT ON auth_user TO folio_runtime")
    cursor.execute("GRANT UPDATE(password) ON auth_user TO folio_runtime")
    cursor.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON api_document,api_documentchunk,api_access,api_job,api_usage,api_memo TO folio_runtime"
    )
    cursor.execute(
        "GRANT USAGE ON SEQUENCE api_document_id_seq,api_documentchunk_id_seq,api_job_id_seq,api_usage_id_seq TO folio_runtime"
    )
