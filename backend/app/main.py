import logging
import time
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from pathlib import Path

from backend.app.api.routes.health import router as health_router
from backend.app.core.config import get_settings
from backend.app.identity.router import router as identity_router
from backend.app.api.routes.tenant_records import router as tenant_records_router
from backend.app.api.routes.imports import router as imports_router
from backend.app.api.routes.integrations import router as integrations_router
from backend.app.api.routes.knowledge import router as knowledge_router
from backend.app.api.routes.ml import router as ml_router
from backend.app.api.routes.analysis import router as analysis_router
from backend.app.api.routes.requests import router as requests_router
from backend.app.api.routes.workflows import router as workflows_router
from backend.app.api.routes.decisions import router as decisions_router
from backend.app.api.routes.automation import router as automation_router
from backend.app.api.routes.audit import router as audit_router
from backend.app.api.routes.monitoring import router as monitoring_router
from backend.app.api.routes.dashboard import router as dashboard_router
from backend.app.api.routes.platform_admin import router as platform_admin_router
from backend.app.api.routes.tenant_admin import router as tenant_admin_router
from backend.app.api.routes.complaints import router as complaints_router
from backend.app.api.routes.financial_transactions import router as financial_transactions_router
from backend.app.api.routes.domain_workflows import router as domain_workflows_router
from backend.app.audit.context import reset_correlation_id, set_correlation_id
from backend.app.monitoring.metrics import record_request


settings = get_settings()

app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="Multi-tenant enterprise decision and automation API",
)

logger = logging.getLogger("backend.http")


@app.middleware("http")
async def observe_request(request: Request, call_next):
    supplied = request.headers.get("x-correlation-id", "")
    safe_correlation = (
        1 <= len(supplied) <= 64
        and supplied.isascii()
        and all(char.isalnum() or char in "._:-" for char in supplied)
    )
    correlation_id = supplied if safe_correlation else str(uuid4())
    token = set_correlation_id(correlation_id)
    started = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        response.headers["X-Correlation-ID"] = correlation_id
        return response
    except Exception as error:
        logger.error(
            "http_request_failed",
            extra={
                "correlation_id": correlation_id,
                "method": request.method,
                "error_category": type(error).__name__,
            },
        )
        raise
    finally:
        duration = time.perf_counter() - started
        record_request(request.method, status_code, duration)
        route = request.scope.get("route")
        route_template = getattr(route, "path", "unmatched")
        logger.info(
            "http_request_completed",
            extra={
                "correlation_id": correlation_id,
                "method": request.method,
                "route": route_template,
                "status_code": status_code,
                "duration_seconds": round(duration, 6),
            },
        )
        reset_correlation_id(token)

app.include_router(health_router)
app.include_router(identity_router)
app.include_router(tenant_records_router)
app.include_router(imports_router)
app.include_router(integrations_router)
app.include_router(knowledge_router)
app.include_router(ml_router)
app.include_router(analysis_router)
app.include_router(requests_router)
app.include_router(workflows_router)
app.include_router(decisions_router)
app.include_router(automation_router)
app.include_router(audit_router)
app.include_router(monitoring_router)
app.include_router(dashboard_router)
app.include_router(platform_admin_router)
app.include_router(tenant_admin_router)
app.include_router(complaints_router)
app.include_router(financial_transactions_router)
app.include_router(domain_workflows_router)

frontend_dir = Path(__file__).resolve().parents[2] / "frontend"
if frontend_dir.is_dir():
    app.mount("/dashboard", StaticFiles(directory=frontend_dir, html=True), name="dashboard")
