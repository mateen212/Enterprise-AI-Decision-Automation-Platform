from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.db.session import get_db
from backend.app.core.config import get_settings
from backend.app.identity.authorization import get_accessible_request
from backend.app.identity.dependencies import get_current_tenant_id, get_current_user
from backend.app.llm.service import (
    AnalysisUnavailable,
    analyze_purchase_request,
    create_provider,
)
from backend.app.llm.provider import LLMProviderError
from backend.app.ml.service import (
    BusinessRequestNotFound,
    ModelConfigurationError,
    ModelUnavailable,
)
from backend.app.models import LLMAnalysis, User


router = APIRouter(prefix="/api/v1/analysis", tags=["LLM Analysis"])


def _analysis_response(record: LLMAnalysis) -> dict:
    return {
        "id": record.id,
        "tenant_id": record.tenant_id,
        "request_id": record.request_id,
        "provider": record.provider_name,
        "model": record.model_name,
        "prompt_version": record.prompt_version,
        "analysis": record.result_json,
        "created_at": record.created_at,
    }


@router.get("/status")
def provider_status(
    _: User = Depends(get_current_user),
):
    """Expose only local provider readiness, never endpoint details."""
    try:
        provider = create_provider()
        status = provider.check_status()
    except (LLMProviderError, AttributeError):
        configured = get_settings()
        provider_name = getattr(configured, "llm_provider", "ollama")
        model_name = (
            getattr(configured, "bedrock_model_id", None)
            if provider_name == "bedrock"
            else "configured local model"
        ) or "configured model"
        return {
            "provider": provider_name,
            "model": model_name,
            "available": False,
            "model_available": False,
            "reason": "local_provider_configuration_invalid",
        }
    return {
        "provider": provider.name,
        "model": provider.model_name,
        **status,
    }


@router.post("/purchase/{request_id}")
def analyze_purchase(
    request_id: UUID,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    if get_accessible_request(db, tenant_id, request_id, current_user) is None:
        raise HTTPException(status_code=404, detail="Business request not found")
    try:
        record = analyze_purchase_request(
            db,
            tenant_id,
            request_id,
            provider=create_provider(),
        )
    except LLMProviderError as error:
        raise HTTPException(
            status_code=503,
            detail="LLM provider is unavailable",
        ) from error
    except BusinessRequestNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ModelUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except ModelConfigurationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except AnalysisUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    return _analysis_response(record)


@router.get("/{analysis_id}")
def get_analysis(
    analysis_id: UUID,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    record = db.scalar(
        select(LLMAnalysis).where(
            LLMAnalysis.tenant_id == tenant_id,
            LLMAnalysis.id == analysis_id,
        )
    )
    if record is None:
        raise HTTPException(status_code=404, detail="Analysis not found")
    if get_accessible_request(db, tenant_id, record.request_id, current_user) is None:
        raise HTTPException(status_code=404, detail="Analysis not found")
    return _analysis_response(record)
