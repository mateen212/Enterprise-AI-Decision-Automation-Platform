from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.db.session import get_db
from backend.app.identity.dependencies import get_current_tenant_id, require_roles
from backend.app.ml.schemas import ModelTrainingRequest
from backend.app.ml.service import (
    BusinessRequestNotFound,
    ModelConfigurationError,
    ModelArtifactUnavailable,
    ModelUnavailable,
    activate_purchase_model,
    predict_purchase_request,
    train_purchase_model,
)
from backend.app.models import MLModel, User


router = APIRouter(prefix="/api/v1/ml", tags=["Machine Learning"])


def _model_response(model: MLModel) -> dict:
    return {
        "id": model.id,
        "tenant_id": model.tenant_id,
        "task_type": model.task_type,
        "model_name": model.model_name,
        "version": model.version,
        "status": model.status,
        "metadata": model.metadata_json,
        "metrics": model.metrics_json,
        "trained_at": model.trained_at,
        "created_at": model.created_at,
    }


@router.post("/purchase-risk/models/train", status_code=status.HTTP_201_CREATED)
def train_model(
    body: ModelTrainingRequest,
    current_user: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    try:
        model = train_purchase_model(
            db,
            tenant_id,
            [example.model_dump() for example in body.examples],
        )
    except ModelConfigurationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return _model_response(model)


@router.post("/purchase-risk/models/{model_id}/activate")
def activate_model(
    model_id: UUID,
    current_user: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    try:
        model = activate_purchase_model(db, tenant_id, model_id)
    except ModelArtifactUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except ModelUnavailable as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ModelConfigurationError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return _model_response(model)


@router.get("/purchase-risk/models")
def list_models(
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    models = db.scalars(
        select(MLModel)
        .where(
            MLModel.tenant_id == tenant_id,
            MLModel.task_type == "purchase_risk",
        )
        .order_by(MLModel.created_at.desc())
    ).all()
    return [_model_response(model) for model in models]


@router.post("/purchase-risk/requests/{request_id}/predict")
def predict_request(
    request_id: UUID,
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    try:
        request, prediction, model = predict_purchase_request(
            db,
            tenant_id,
            request_id,
        )
    except BusinessRequestNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ModelUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except ModelArtifactUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except ModelConfigurationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {
        "request_id": request.id,
        "prediction_id": prediction.id,
        "model_id": model.id,
        "model_version": model.version,
        "prediction": prediction.prediction,
        "confidence": prediction.confidence,
        "features": prediction.features_summary,
        "created_at": prediction.created_at,
        "decision_authority": "advisory_only",
    }
