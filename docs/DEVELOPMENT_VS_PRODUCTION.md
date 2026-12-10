# Development and Production Boundaries

## Application runtime

Production application code is the FastAPI modular monolith under `backend/app/`; migrations and models are in `backend/migrations/` and `backend/app/models/`. The browser UI is static HTML/JavaScript in `frontend/`, served by the API. The development Dockerfile runs Uvicorn with reload. The production Dockerfile uses a pinned base digest, a non-root user, and an exec-form Uvicorn entrypoint.

The platform's purchase-order integration is mock-only. PostgreSQL source integration and the Ollama LLM adapter are code paths, but their availability depends on configuration and external services. No live ERP, payment, or AWS integration is bundled.

## Dependencies and tests

- `backend/requirements.txt` contains version ranges and `pytest` for development/test use.
- `backend/requirements.lock` pins the full test environment.
- `backend/requirements-production.lock` pins runtime packages without pytest.
- CI runs the Python suite against disposable PostgreSQL and checks the dashboard JavaScript.
- Keep tests and test fixtures under `backend/app/tests/`; do not include them in the production lock/image as a runtime dependency.

## Configuration and data

`.env.example` is the safe configuration template. Local `.env` files are ignored and must not be committed or copied into images. Development Compose provisions a local persistent database; tests and migration rehearsals must target disposable PostgreSQL. Production Compose expects an externally managed database and required runtime settings; it does not provision or migrate a production database automatically.

The tracked `data/sample/` CSV is synthetic/example input. `data/synthetic/` is currently guidance only. Do not place real customer records in either directory. The ignored `models/artifacts/` tree contains local classifier artifacts and Hugging Face cache; it is not a source-of-truth artifact registry and must not be assumed to deploy with the application.

## Runtime and build artifacts

Classifier binaries, embedding caches, Python bytecode, local uploads, and database volumes are generated/runtime state. They are excluded from source control or represented by `.gitkeep` placeholders. Do not delete local model caches during repository cleanup: they may be expensive to recreate and are outside Git. Production persistence, backups, and artifact distribution require an approved durable storage design.
