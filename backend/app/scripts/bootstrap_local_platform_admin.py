"""Create the first platform administrator for a local development database.

The script calls the regular platform bootstrap API using a randomly generated,
process-local one-time token. It never prints or persists that token.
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


DEFAULT_CREDENTIAL_FILE = Path("/app/data/platform-admin-login.txt")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-local-database", action="store_true")
    parser.add_argument("--email", required=True)
    parser.add_argument("--credentials-file", type=Path, default=DEFAULT_CREDENTIAL_FILE)
    args = parser.parse_args()
    if not args.confirm_local_database:
        parser.error("--confirm-local-database is required")

    if os.environ.get("ALLOW_LOCAL_PLATFORM_BOOTSTRAP", "").lower() != "true":
        print("Set ALLOW_LOCAL_PLATFORM_BOOTSTRAP=true for this one-time local operation.", file=sys.stderr)
        return 1

    bootstrap_token = secrets.token_urlsafe(48)
    password = secrets.token_urlsafe(32)
    os.environ["PLATFORM_BOOTSTRAP_TOKEN"] = bootstrap_token

    try:
        from backend.app.core.config import get_settings

        settings = get_settings()
        database_url = make_url(settings.database_url)
        if settings.environment != "development":
            raise RuntimeError("Platform bootstrap is available only in development")
        if database_url.host not in {"db", "localhost", "127.0.0.1"} or database_url.database != "enterprise_ai":
            raise RuntimeError("Refusing bootstrap: database is not the local Compose enterprise_ai database")

        from backend.app.db.session import SessionLocal
        from backend.app.main import app
        from backend.app.models import PlatformAdmin
        from fastapi.testclient import TestClient

        with SessionLocal() as db:
            admin_count = db.scalar(select(func.count()).select_from(PlatformAdmin)) or 0
        if admin_count:
            raise RuntimeError("Refusing bootstrap: a platform administrator already exists")

        credentials = {
            "email": args.email.lower(),
            "password": password,
            "platform_login_url": "http://localhost:8000/dashboard/platform.html",
            "created_for": "local development only",
        }
        args.credentials_file.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(args.credentials_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(credentials, stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(args.credentials_file, 0o600)

        try:
            with TestClient(app) as client:
                response = client.post(
                    "/api/v1/platform/bootstrap",
                    json={
                        "bootstrap_token": bootstrap_token,
                        "email": args.email,
                        "password": password,
                    },
                )
            if response.status_code != 201:
                args.credentials_file.unlink(missing_ok=True)
                print(f"Platform bootstrap failed with HTTP {response.status_code}.", file=sys.stderr)
                return 1
        except Exception:
            args.credentials_file.unlink(missing_ok=True)
            raise

        print("Created the first local development platform administrator.")
        print(f"Email: {args.email.lower()}")
        print(f"Credentials saved to: {args.credentials_file}")
        print("The generated password and one-time bootstrap token were not printed.")
        return 0
    except Exception as error:
        print(f"Local platform bootstrap failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
