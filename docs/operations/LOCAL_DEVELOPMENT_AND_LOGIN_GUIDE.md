# Local Development and Login Guide

This guide covers the local Docker Compose development application. It does not provide production credentials or enable public registration.

## Prerequisites

- Docker Desktop with Compose v2.
- A configured local `.env` file. Never paste its values into source control, chat, or support logs.
- The repository checked out locally.

The Compose project runs the FastAPI application and PostgreSQL 17 with pgvector. The API serves the static frontend from the same origin; there is no separate frontend service. The API is exposed at `http://localhost:8000`; PostgreSQL is bound to `127.0.0.1:5432` and should normally be accessed through the API container.

## Start and check services

From the repository root:

```sh
docker compose up -d --build db api
docker compose ps
curl -fsS http://localhost:8000/health/ready
```

The readiness response should show `status: ready` and `database: connected`. Do not run migrations against the persistent local database unless you intend to perform a planned schema upgrade and have checked the database identity and backup first.

## Dashboard URLs

- Tenant application and sign-in: <http://localhost:8000/dashboard/>
- Platform administration: <http://localhost:8000/dashboard/platform.html>
- API documentation: <http://localhost:8000/docs>

Do not open a frontend file with a `file://` URL. `file:///dashboard/platform.html` points to a path on the computer's filesystem and cannot resolve the app's routes or same-origin API calls. Use the HTTP URLs above. The platform page is a separate administrator surface; its bootstrap form requires the same one-time platform bootstrap token to be configured on the server. The token must be 32–512 characters. Use a cryptographically random value of at least 32 characters, configure it for the API process, and enter that exact value in the bootstrap form. If the token is missing or mismatched, the API rejects bootstrap. If it is shorter than 32 characters, settings validation prevents the API from starting.

## Authentication and account availability

Tenant login requires the tenant ID, email, and password. The access token stays in page memory and is cleared when the tab is closed or the user signs out. Tokens expire according to `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` (30 minutes by default). Refreshing the page clears the session and requires signing in again.

Tenant registration exists as `POST /api/v1/auth/register`, but it is disabled by default. There is no pre-created seed account, and there is no password-reset flow. The local development bootstrap below creates a real tenant, user, and `admin` role through the application's password hashing code. It only runs in development, requires an explicit one-time flag, requires the local Compose database host/name, and refuses to run if any tenant, user, or platform administrator already exists.

The first local platform administrator is `mateenzahid1598@gmail.com`; its generated password is stored in `data/platform-admin-login.txt` with mode `600` and excluded from Git. The one-time bootstrap token used to create this account was generated in process and discarded; it is not needed for platform login. Before logging in, correct or remove the invalid short `PLATFORM_BOOTSTRAP_TOKEN` entry from your local environment configuration and restart the API. The platform admin then signs in at the platform administration URL above. Do not submit the bootstrap form again; bootstrap is already complete.

## Create the initial local development account

Run this only for a clean local Compose database. It does not reset the database or run migrations:

```sh
docker compose run --rm --no-deps \
  -e ALLOW_LOCAL_DEV_BOOTSTRAP=true \
  api python -m backend.app.scripts.bootstrap_local_dev_admin \
  --confirm-local-database
```

The script generates a cryptographically random password, creates the `Local Development` tenant (`local-development`) and its tenant administrator, and writes the tenant ID/email/password to `data/local-dev-login.txt`. The file is created with mode `600` and is excluded from Git. The command prints the tenant ID and email, but never prints the password. Read the file locally when signing in and keep it private. The bootstrap is one-time; it refuses to overwrite the file or add a second account.

Sign in at <http://localhost:8000/dashboard/> with the tenant ID, email, and generated password from that file. The platform administrator page is not bootstrapped by this tenant account.

The current local development tenant is `Local Development` (`local-development`), tenant ID `47d201b7-44e8-4f45-81d9-159b0ef5389e`, with login email `dev-admin@local.example.com`. Its password is only in `data/local-dev-login.txt`; it is intentionally not repeated in documentation.

## Change the password

After signing in, expand **Change password** in the Session card and enter the current password and a new password of at least 12 characters. The form calls `POST /api/v1/auth/change-password` with the current user's bearer token. Existing access tokens remain valid until they expire; sign out in each open tab and sign in again with the new password.

## Stop services without deleting data

```sh
docker compose stop api db
```

This stops the services while preserving the PostgreSQL volume. Do not use `docker compose down -v` to stop the app; `-v` deletes Compose-managed database volumes.

## Logs

```sh
docker compose logs --tail=100 api
docker compose logs --tail=100 db
```

Never share logs without checking that they contain no sensitive data. The login and bootstrap code should not log passwords or invitation tokens.

## Troubleshooting

- `ERR_FILE_NOT_FOUND`: replace the `file://` address with `http://localhost:8000/dashboard/` or `/dashboard/platform.html`.
- Connection refused: run `docker compose ps`, confirm `api` and `db` are running, then check `/health/ready` and recent API/database logs.
- Dashboard loads but JavaScript fails: request `/dashboard/app.js` and check the browser console; the frontend and API must use the same `localhost:8000` origin.
- Invalid login: confirm all three tenant credentials in the local-only file. There are no default passwords. A wrong tenant ID and wrong password both return the same authentication error.
- Bootstrap refuses because the database is not empty: stop and inspect the existing account state. Do not reset the database just to create another user. Use existing tenant administration or an explicitly planned account-recovery procedure.
- Bootstrap token or platform login: platform bootstrap is separate from tenant login. It is unavailable unless the operator has explicitly configured a strong `PLATFORM_BOOTSTRAP_TOKEN` for the local server; no default platform credentials exist.
