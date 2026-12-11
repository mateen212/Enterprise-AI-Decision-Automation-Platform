from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.db.session import get_db
from backend.app.core.config import get_settings
from backend.app.identity.authorization import get_accessible_request
from backend.app.identity.dependencies import get_current_tenant_id, get_current_user, require_roles
from backend.app.ml.schemas import ModelTrainingRequest, TrainingExample
from backend.app.ml.service import (
    BusinessRequestNotFound,
    ModelConfigurationError,
    ModelArtifactUnavailable,
    ModelUnavailable,
    activate_purchase_model,
    predict_purchase_request,
    train_purchase_model,
)
from backend.app.ml.improvement import (
    ImprovementConflict,
    create_drift_report,
    create_synthetic_bootstrap_candidate,
    prepare_dataset,
    resolve_model_promotion,
    train_and_evaluate_dataset,
)
from backend.app.models import (
    BusinessRequest,
    MLModel,
    MLModelDeployment,
    ModelDataset,
    ModelPromotionApproval,
    ModelTrainingJob,
    RequestEvent,
    Tenant,
    User,
    VerifiedFeedback,
)


router = APIRouter(prefix="/api/v1/ml", tags=["Machine Learning"])


class FeedbackCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(pattern="^(low|elevated)$")


class PromotionResolve(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: str = Field(pattern="^(approved|rejected)$")


class SyntheticBootstrapRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    examples: list[TrainingExample] = Field(min_length=40, max_length=10000)


def _require_any_role(db: Session, user: User, tenant_id: UUID, allowed: set[str]):
    from backend.app.identity.service import get_user_roles

    if not set(get_user_roles(db, user.id, tenant_id)).intersection(allowed):
        raise HTTPException(status_code=403, detail="Insufficient permissions")


def _dataset_response(dataset: ModelDataset) -> dict:
    return {
        "id": dataset.id,
        "version": dataset.version,
        "snapshot_hash": dataset.snapshot_hash,
        "row_count": dataset.row_count,
        "train_count": dataset.train_count,
        "validation_count": dataset.validation_count,
        "test_count": dataset.test_count,
        "created_at": dataset.created_at,
    }


def _promotion_response(approval: ModelPromotionApproval) -> dict:
    return {
        "id": approval.id,
        "model_id": approval.model_id,
        "dataset_id": approval.dataset_id,
        "status": approval.status,
        "requested_by": approval.requested_by,
        "resolved_by": approval.resolved_by,
        "evaluation": approval.evaluation_json,
    }


def _training_job_response(job: ModelTrainingJob) -> dict:
    return {
        "id": job.id,
        "dataset_id": job.dataset_id,
        "model_id": job.model_id,
        "status": job.status,
        "feature_schema_version": job.feature_schema_version,
        "configuration": job.configuration_json,
        "error_category": job.error_category,
        "started_at": job.started_at,
        "completed_at": job.completed_at,
    }


def _drift_response(report) -> dict:
    return {
        "id": report.id,
        "model_id": report.model_id,
        "observed_count": report.observed_count,
        "baseline_distribution": report.baseline_distribution,
        "observed_distribution": report.observed_distribution,
        "psi": report.psi,
        "threshold": report.threshold,
        "recommendation": report.recommendation,
        "created_at": report.created_at,
    }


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


@router.post("/purchase-risk/models/bootstrap", status_code=status.HTTP_201_CREATED)
def bootstrap_initial_model(
    body: SyntheticBootstrapRequest,
    current_user: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    if get_settings().environment != "development":
        raise HTTPException(
            status_code=403,
            detail="Synthetic initial-model bootstrap is available only in local development",
        )
    db.execute(select(Tenant.id).where(Tenant.id == tenant_id).with_for_update()).one()
    deployment = db.get(MLModelDeployment, (tenant_id, "purchase_risk"))
    if deployment is not None:
        raise HTTPException(
            status_code=409,
            detail="An active purchase-risk model already exists",
        )
    try:
        dataset, model, promotion, job = create_synthetic_bootstrap_candidate(
            db,
            tenant_id,
            current_user.id,
            [example.model_dump() for example in body.examples],
        )
    except ImprovementConflict as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail="Synthetic model data could not be split") from error
    return {
        "dataset": _dataset_response(dataset),
        "model": _model_response(model),
        "promotion": _promotion_response(promotion),
        "training_job": _training_job_response(job),
        "provenance": "synthetic_demo",
        "activation": "not_activated",
    }


@router.post("/purchase-risk/models/{model_id}/activate")
def activate_model(
    model_id: UUID,
    current_user: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    try:
        model = activate_purchase_model(db, tenant_id, model_id, current_user.id)
    except ModelArtifactUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except ModelUnavailable as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ModelConfigurationError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return _model_response(model)


@router.post("/feedback/requests/{request_id}", status_code=status.HTTP_201_CREATED)
def verify_request_feedback(
    request_id: UUID,
    body: FeedbackCreate,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    _require_any_role(db, current_user, tenant_id, {"admin", "model_reviewer"})
    request = db.scalar(select(BusinessRequest).where(
        BusinessRequest.tenant_id == tenant_id,
        BusinessRequest.id == request_id,
    ).with_for_update())
    if request is None:
        raise HTTPException(status_code=404, detail="Request not found")
    if request.status not in {"approved", "rejected", "completed"}:
        raise HTTPException(status_code=409, detail="Request has no finalized business outcome")
    if request.submitted_by == current_user.id:
        raise HTTPException(status_code=403, detail="Submitters cannot verify their own training label")
    existing = db.scalar(select(VerifiedFeedback).where(
        VerifiedFeedback.tenant_id == tenant_id,
        VerifiedFeedback.request_id == request.id,
    ).with_for_update())
    if existing is not None:
        raise HTTPException(status_code=409, detail="Feedback already exists for this request")
    from datetime import datetime, timezone
    feedback = VerifiedFeedback(
        id=uuid4(),
        tenant_id=tenant_id,
        request_id=request.id,
        label=body.label,
        provenance="human_verified",
        verified=True,
        verified_by=current_user.id,
        verified_at=datetime.now(timezone.utc),
    )
    db.add(feedback)
    db.add(RequestEvent(
        tenant_id=tenant_id,
        request_id=request.id,
        actor_user_id=current_user.id,
        event_type="model_feedback_verified",
        event_data={"label": body.label, "provenance": "human_verified"},
        previous_state=request.status,
        new_state=request.status,
    ))
    from backend.app.audit.service import append_audit_event
    append_audit_event(
        db,
        tenant_id=tenant_id,
        actor_user_id=current_user.id,
        entity_type="verified_feedback",
        entity_id=feedback.id,
        event_type="model_feedback_verified",
        source="module_11",
        request_id=request.id,
        outcome=body.label,
        metadata={"provenance": "human_verified"},
    )
    db.commit()
    db.refresh(feedback)
    return {"id": feedback.id, "request_id": feedback.request_id, "label": feedback.label, "verified": feedback.verified}


@router.post("/datasets", status_code=status.HTTP_201_CREATED)
def create_improvement_dataset(
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    _require_any_role(db, current_user, tenant_id, {"admin", "model_reviewer"})
    try:
        dataset = prepare_dataset(db, tenant_id, current_user.id)
    except ImprovementConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return _dataset_response(dataset)


@router.get("/datasets")
def list_improvement_datasets(
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    _require_any_role(db, current_user, tenant_id, {"admin", "model_reviewer", "model_approver"})
    rows = db.scalars(select(ModelDataset).where(
        ModelDataset.tenant_id == tenant_id,
    ).order_by(ModelDataset.created_at.desc()).limit(100)).all()
    return [_dataset_response(row) for row in rows]


@router.post("/datasets/{dataset_id}/train", status_code=status.HTTP_201_CREATED)
def train_improvement_candidate(
    dataset_id: UUID,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    _require_any_role(db, current_user, tenant_id, {"admin", "model_reviewer"})
    try:
        model, approval, job = train_and_evaluate_dataset(db, tenant_id, current_user.id, dataset_id)
    except ImprovementConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {
        "model": _model_response(model),
        "promotion": _promotion_response(approval),
        "training_job": _training_job_response(job),
    }


@router.get("/training-jobs")
def list_training_jobs(
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    _require_any_role(db, current_user, tenant_id, {"admin", "model_reviewer", "model_approver"})
    rows = db.scalars(select(ModelTrainingJob).where(
        ModelTrainingJob.tenant_id == tenant_id,
    ).order_by(ModelTrainingJob.created_at.desc()).limit(100)).all()
    return [_training_job_response(row) for row in rows]


@router.post("/models/{model_id}/drift-check", status_code=status.HTTP_201_CREATED)
def run_model_drift_check(
    model_id: UUID,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    _require_any_role(db, current_user, tenant_id, {"admin", "model_reviewer"})
    from backend.app.core.config import get_settings
    try:
        report = create_drift_report(
            db,
            tenant_id,
            current_user.id,
            model_id,
            get_settings().model_drift_psi_threshold,
        )
    except ImprovementConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return _drift_response(report)


@router.get("/models/{model_id}/promotion-review")
def get_promotion_review(
    model_id: UUID,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    _require_any_role(db, current_user, tenant_id, {"admin", "model_reviewer", "model_approver"})
    approval = db.scalar(select(ModelPromotionApproval).where(
        ModelPromotionApproval.tenant_id == tenant_id,
        ModelPromotionApproval.model_id == model_id,
    ))
    if approval is None:
        raise HTTPException(status_code=404, detail="Promotion review not found")
    return _promotion_response(approval)


@router.post("/models/{model_id}/promotion-review")
def resolve_promotion_review(
    model_id: UUID,
    body: PromotionResolve,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    _require_any_role(db, current_user, tenant_id, {"admin", "model_approver"})
    try:
        approval = resolve_model_promotion(db, tenant_id, current_user.id, model_id, body.decision)
    except ImprovementConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return _promotion_response(approval)


@router.get("/purchase-risk/models")
def list_models(
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    _require_any_role(
        db, current_user, tenant_id,
        {"admin", "decision_evaluator", "model_reviewer", "model_approver"},
    )
    models = db.scalars(
        select(MLModel)
        .where(
            MLModel.tenant_id == tenant_id,
            MLModel.task_type == "purchase_risk",
        )
        .order_by(MLModel.created_at.desc())
    ).all()
    promotions = db.scalars(select(ModelPromotionApproval).where(
        ModelPromotionApproval.tenant_id == tenant_id,
    )).all()
    promotion_status = {row.model_id: row.status for row in promotions}
    return [
        {**_model_response(model), "promotion_status": promotion_status.get(model.id)}
        for model in models
    ]


@router.post("/purchase-risk/requests/{request_id}/predict")
def predict_request(
    request_id: UUID,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    if get_accessible_request(db, tenant_id, request_id, current_user) is None:
        raise HTTPException(status_code=404, detail="Business request not found")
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
