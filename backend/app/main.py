from fastapi import FastAPI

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


settings = get_settings()

app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="Multi-tenant enterprise decision and automation API",
)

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