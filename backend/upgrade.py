"""Apply Alembic before app startup. Compose optionally provisions a restricted role."""

import os, argparse, getpass
from pathlib import Path
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from psycopg import sql
from database import engine, sqlite


def migrate():
    config = Config()
    config.set_main_option(
        "script_location", str(Path(__file__).with_name("migrations"))
    )
    with engine.begin() as conn:
        if not sqlite:
            conn.execute(text("SELECT pg_advisory_xact_lock(548320)"))
        config.attributes["connection"] = conn
        command.upgrade(config, "head")


def grant_role():
    with engine.begin() as conn, conn.connection.driver_connection.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_roles WHERE rolname='folio_runtime'")
        if not cursor.fetchone():
            cursor.execute(
                sql.SQL("CREATE ROLE folio_runtime LOGIN PASSWORD {}").format(
                    sql.Literal(os.environ["RUNTIME_PASSWORD"])
                )
            )
        cursor.execute("GRANT USAGE ON SCHEMA public TO folio_runtime")
        cursor.execute("GRANT SELECT, INSERT ON auth_user TO folio_runtime")
        cursor.execute(
            "GRANT SELECT, INSERT, UPDATE, DELETE ON api_invitation TO folio_runtime"
        )
        cursor.execute(
            "GRANT USAGE ON SEQUENCE auth_user_id_seq,api_invitation_id_seq TO folio_runtime"
        )
        cursor.execute("GRANT UPDATE(password) ON auth_user TO folio_runtime")
        cursor.execute(
            "GRANT SELECT, INSERT, UPDATE, DELETE ON api_document,api_documentchunk,api_access,api_job,api_usage,api_memo TO folio_runtime"
        )
        cursor.execute(
            "GRANT USAGE ON SEQUENCE api_document_id_seq,api_documentchunk_id_seq,api_job_id_seq,api_usage_id_seq TO folio_runtime"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--create-user", metavar="USERNAME")
    parser.add_argument("--grant-role", action="store_true")
    args = parser.parse_args()
    migrate()
    if args.grant_role:
        grant_role()
    if args.create_user:
        from auth import create_user

        password = getpass.getpass("New password: ")
        if password != getpass.getpass("Repeat password: "):
            raise SystemExit("Passwords differ")
        create_user(args.create_user, password)
