"""Apply Alembic migrations and grant the application a restricted DB role.

Run only as a one-off deployment task with the RDS-managed migration
credentials. The long-running web service must use the separate
DATABASE_RUNTIME_PASSWORD secret and role below.
"""

import base64
import hashlib
import hmac
import os
import secrets
import sys

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from psycopg import sql

from backend.app.core.config import get_settings


RUNTIME_ROLE = "enterprise_ai_app"
SCRAM_ITERATIONS = 4096


def _scram_verifier(password: str, salt: bytes | None = None) -> str:
    """Build a PostgreSQL SCRAM-SHA-256 verifier without logging raw password."""
    salt = salt or secrets.token_bytes(16)
    salted = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, SCRAM_ITERATIONS
    )
    client_key = hmac.new(salted, b"Client Key", hashlib.sha256).digest()
    stored_key = hashlib.sha256(client_key).digest()
    server_key = hmac.new(salted, b"Server Key", hashlib.sha256).digest()

    def encoded(value: bytes) -> str:
        return base64.b64encode(value).decode("ascii")

    return (
        f"SCRAM-SHA-256${SCRAM_ITERATIONS}:{encoded(salt)}$"
        f"{encoded(stored_key)}:{encoded(server_key)}"
    )


def main() -> int:
    runtime_password = os.environ.get("DATABASE_RUNTIME_PASSWORD")
    if (
        not runtime_password
        or len(runtime_password) < 32
        or any(not 33 <= ord(character) <= 126 for character in runtime_password)
    ):
        print(
            "DATABASE_RUNTIME_PASSWORD must be at least 32 printable ASCII characters.",
            file=sys.stderr,
        )
        return 2

    stage = "database migrations"
    try:
        command.upgrade(Config("alembic.ini"), "head")
        stage = "runtime-role provisioning"
        settings = get_settings()
        with create_engine(settings.database_url, pool_pre_ping=True).begin() as connection:
            database_name = settings.database_name or connection.execute(
                text("SELECT current_database()")
            ).scalar_one()
            role_exists = connection.execute(
                text("SELECT 1 FROM pg_roles WHERE rolname = :role"),
                {"role": RUNTIME_ROLE},
            ).scalar_one_or_none()
            raw = connection.connection.driver_connection
            role_statement = sql.SQL("{} ROLE {} WITH LOGIN PASSWORD {}").format(
                sql.SQL("ALTER" if role_exists else "CREATE"),
                sql.Identifier(RUNTIME_ROLE),
                sql.Literal(_scram_verifier(runtime_password)),
            )
            connection.exec_driver_sql(role_statement.as_string(raw))
            stage = "runtime-role database grants"
            grant_connect = sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                sql.Identifier(database_name), sql.Identifier(RUNTIME_ROLE)
            )
            connection.exec_driver_sql(grant_connect.as_string(raw))
            connection.execute(text("GRANT USAGE ON SCHEMA public TO enterprise_ai_app"))
            connection.execute(text("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO enterprise_ai_app"))
            connection.execute(text("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO enterprise_ai_app"))
            connection.execute(text("REVOKE ALL ON TABLE alembic_version FROM enterprise_ai_app"))
            stage = "runtime-role default grants"
            master_role = settings.database_username
            if not master_role:
                raise RuntimeError("Migration database role is not configured")
            default_privileges = sql.SQL(
                "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA public "
                "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {}"
            ).format(sql.Identifier(master_role), sql.Identifier(RUNTIME_ROLE))
            connection.exec_driver_sql(default_privileges.as_string(raw))
            default_sequences = sql.SQL(
                "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA public "
                "GRANT USAGE, SELECT ON SEQUENCES TO {}"
            ).format(sql.Identifier(master_role), sql.Identifier(RUNTIME_ROLE))
            connection.exec_driver_sql(default_sequences.as_string(raw))
        print("Database migrations completed and restricted application grants applied.")
        return 0
    except Exception as error:
        # Avoid provider, SQL, and connection exceptions because some drivers
        # can include database identity or parameter details in their text.
        print(
            f"{stage} failed ({type(error).__name__}); inspect protected task logs.",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
