"""Create one tenant administrator in a clean local development database.

This bootstrap is intentionally unavailable outside the local Compose database.
It creates normal tenant/user/role records with the application's password
hashing implementation; it does not create or bypass an authenticated session.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.engine import make_url

from backend.app.core.config import get_settings
from backend.app.db.session import SessionLocal
from backend.app.identity.service import register_tenant_admin
from backend.app.models import PlatformAdmin, Tenant, User


DEFAULT_EMAIL = "dev-admin@local.example.com"
DEFAULT_TENANT = "Local Development"
DEFAULT_CREDENTIAL_FILE = Path("/app/data/local-dev-login.txt")


def _require_local_development_database() -> None:
    settings = get_settings()
    if settings.environment != "development":
        raise RuntimeError("Local bootstrap is only available in development")
    if os.environ.get("ALLOW_LOCAL_DEV_BOOTSTRAP", "").lower() != "true":
        raise RuntimeError("Set ALLOW_LOCAL_DEV_BOOTSTRAP=true for this one-time operation")

    url = make_url(settings.database_url)
    if url.host not in {"db", "localhost", "127.0.0.1"} or url.database != "enterprise_ai":
        raise RuntimeError("Refusing bootstrap: database is not the local Compose enterprise_ai database")


def _create_credentials_file(path: Path, contents: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        path.unlink(missing_ok=True)
        raise
    os.chmod(path, 0o600)


def bootstrap_local_dev_admin(credentials_path: Path = DEFAULT_CREDENTIAL_FILE) -> dict[str, str]:
    _require_local_development_database()
    password = secrets.token_urlsafe(32)

    with SessionLocal() as db:
        counts = {
            "tenants": db.scalar(select(func.count()).select_from(Tenant)) or 0,
            "users": db.scalar(select(func.count()).select_from(User)) or 0,
            "platform_admins": db.scalar(select(func.count()).select_from(PlatformAdmin)) or 0,
        }
        if any(counts.values()):
            raise RuntimeError(
                "Refusing bootstrap: the local database is not empty "
                f"(tenant/user/platform-admin counts: {counts['tenants']}/"
                f"{counts['users']}/{counts['platform_admins']})"
            )

        credential_data = {
            "tenant_name": DEFAULT_TENANT,
            "tenant_slug": "local-development",
            "email": DEFAULT_EMAIL,
            "password": password,
            "dashboard_url": "http://localhost:8000/dashboard/",
            "created_for": "local development only",
        }
        _create_credentials_file(
            credentials_path,
            json.dumps(credential_data, indent=2) + "\n",
        )
        try:
            user = register_tenant_admin(
                db=db,
                tenant_name=DEFAULT_TENANT,
                email=DEFAULT_EMAIL,
                password=password,
            )
        except Exception:
            credentials_path.unlink(missing_ok=True)
            raise

        credential_data["tenant_id"] = str(user.tenant_id)
        # Add the server-generated tenant ID to the already protected file.
        credentials_path.write_text(json.dumps(credential_data, indent=2) + "\n", encoding="utf-8")
        os.chmod(credentials_path, 0o600)
        return {"tenant_id": str(user.tenant_id), "email": DEFAULT_EMAIL}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--confirm-local-database",
        action="store_true",
        help="confirm creation in the local Compose development database",
    )
    parser.add_argument(
        "--credentials-file",
        type=Path,
        default=DEFAULT_CREDENTIAL_FILE,
        help="local-only path for the generated login (default: %(default)s)",
    )
    args = parser.parse_args()
    if not args.confirm_local_database:
        parser.error("--confirm-local-database is required")

    try:
        created = bootstrap_local_dev_admin(args.credentials_file)
    except Exception as error:
        print(f"Local development bootstrap failed: {error}", file=sys.stderr)
        return 1

    print("Created the Local Development tenant administrator.")
    print(f"Tenant ID: {created['tenant_id']}")
    print(f"Email: {created['email']}")
    print(f"Credentials saved to: {args.credentials_file}")
    print("The generated password is not printed. The credentials file is mode 600 and ignored by Git.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
