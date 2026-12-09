from fastapi import FastAPI

from backend.app.api.routes.health import router as health_router
from backend.app.core.config import get_settings
from backend.app.identity.router import router as identity_router
from backend.app.api.routes.tenant_records import router as tenant_records_router
from backend.app.api.routes.imports import router as imports_router
from backend.app.api.routes.integrations import router as integrations_router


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