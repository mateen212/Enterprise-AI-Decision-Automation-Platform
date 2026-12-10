from fastapi import APIRouter, Depends, Response

from backend.app.identity.dependencies import require_roles
from backend.app.models import User
from backend.app.monitoring.metrics import render_metrics


router = APIRouter(prefix="/internal/metrics", tags=["Monitoring"])


@router.get("", response_class=Response)
def metrics(_: User = Depends(require_roles("admin", "auditor"))):
    return Response(render_metrics(), media_type="text/plain; version=0.0.4")
