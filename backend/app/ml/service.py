from collections import Counter
from datetime import datetime, timezone
import hashlib
from io import BytesIO
import json
import math
from pathlib import Path
import pickle
from uuid import UUID, uuid4

import joblib
from sklearn.feature_extraction import DictVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.decisions.payload import canonical_decision_payload
from backend.app.ml.schemas import PURCHASE_FEATURES
from backend.app.ml.artifact_storage import (
    ArtifactStorageError,
    create_model_artifact_storage,
)
from backend.app.models import (
    BusinessRequest,
    MLModel,
    MLModelDeployment,
    MLPrediction,
    ModelPromotionApproval,
    ModelTrainingJob,
    Tenant,
)


TASK_TYPE = "purchase_risk"
MINIMUM_ACTIVATION_ACCURACY = 0.6


class ModelConfigurationError(ValueError):
    pass


class ModelUnavailable(RuntimeError):
    pass


class ModelArtifactUnavailable(RuntimeError):
    pass


class BusinessRequestNotFound(LookupError):
    pass


def _artifact_path(tenant_id: UUID, model_id: UUID) -> Path:
    root = Path(get_settings().model_artifact_root).resolve()
    path = (root / str(tenant_id) / f"{model_id.hex}.joblib").resolve()
    if not path.is_relative_to(root):
        raise ModelConfigurationError("Model artifact path escaped its root")
    return path


def _artifact_storage():
    return create_model_artifact_storage(
        get_settings(),
        local_path_resolver=_artifact_path,
    )


def _write_artifact(tenant_id: UUID, model_id: UUID, content: bytes) -> None:
    _artifact_storage().put(tenant_id, model_id, content)


def _read_artifact(tenant_id: UUID, model_id: UUID) -> bytes:
    return _artifact_storage().get(tenant_id, model_id)


def _delete_artifact(tenant_id: UUID, model_id: UUID) -> None:
    _artifact_storage().delete(tenant_id, model_id)


def _canonical_training_data(examples: list[dict]) -> str:
    return json.dumps(
        examples,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )


def train_purchase_model(
    db: Session,
    tenant_id: UUID,
    examples: list[dict],
) -> MLModel:
    labels = [example["label"] for example in examples]
    distribution = Counter(labels)
    if len(distribution) < 2 or min(distribution.values()) < 2:
        raise ModelConfigurationError(
            "Training requires at least two examples for each of two labels"
        )
    features = [example["features"] for example in examples]
    x_train, x_test, y_train, y_test = train_test_split(
        features,
        labels,
        test_size=0.25,
        random_state=42,
        stratify=labels,
    )
    pipeline = Pipeline(
        [
            ("vectorizer", DictVectorizer(sparse=True)),
            (
                "classifier",
                LogisticRegression(
                    max_iter=1000,
                    class_weight="balanced",
                    random_state=42,
                ),
            ),
        ]
    )
    pipeline.fit(x_train, y_train)
    accuracy = float(accuracy_score(y_test, pipeline.predict(x_test)))
    model_id = uuid4()
    artifact_buffer = BytesIO()
    joblib.dump(pipeline, artifact_buffer)
    artifact_bytes = artifact_buffer.getvalue()
    _write_artifact(tenant_id, model_id, artifact_bytes)
    canonical_data = _canonical_training_data(examples)
    model = MLModel(
        id=model_id,
        tenant_id=tenant_id,
        task_type=TASK_TYPE,
        model_name="purchase_risk_logistic_regression",
        version=f"v1-{model_id.hex[:12]}",
        status="candidate",
        metadata_json={
            "algorithm": "DictVectorizer+LogisticRegression",
            "training_samples": len(examples),
            "label_distribution": dict(distribution),
            "feature_schema_version": "purchase-risk-features-v1",
        },
        artifact_key=f"{tenant_id}/{model_id.hex}.joblib",
        training_data_hash=hashlib.sha256(
            canonical_data.encode("utf-8")
        ).hexdigest(),
        metrics_json={
            "holdout_accuracy": accuracy,
            "holdout_samples": len(y_test),
        },
        trained_at=datetime.now(timezone.utc),
        created_at=datetime.now(timezone.utc),
    )
    db.add(model)
    artifact_digest = hashlib.sha256(artifact_bytes).hexdigest()
    model.metadata_json["artifact_sha256"] = artifact_digest
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        _delete_artifact(tenant_id, model_id)
        raise
    db.refresh(model)
    return model


def activate_purchase_model(
    db: Session,
    tenant_id: UUID,
    model_id: UUID,
    actor_user_id: UUID | None = None,
) -> MLModel:
    db.execute(
        select(Tenant.id)
        .where(Tenant.id == tenant_id)
        .with_for_update()
    ).one()
    model = db.scalar(
        select(MLModel).where(
            MLModel.tenant_id == tenant_id,
            MLModel.id == model_id,
            MLModel.task_type == TASK_TYPE,
        )
    )
    if model is None:
        raise ModelUnavailable("Model not found")
    promotion = db.scalar(select(ModelPromotionApproval).where(
        ModelPromotionApproval.tenant_id == tenant_id,
        ModelPromotionApproval.model_id == model_id,
    ).with_for_update())
    if promotion is None or promotion.status != "approved":
        raise ModelConfigurationError(
            "Candidate model requires an independent promotion approval"
        )
    expected_artifact_key = f"{tenant_id}/{model.id.hex}.joblib"
    if model.artifact_key != expected_artifact_key:
        raise ModelArtifactUnavailable("Candidate model artifact is unavailable")
    expected_checksum = (model.metadata_json or {}).get("artifact_sha256")
    try:
        artifact_bytes = _read_artifact(tenant_id, model.id)
    except (FileNotFoundError, ArtifactStorageError) as error:
        raise ModelArtifactUnavailable("Candidate model artifact is unavailable") from error
    actual_checksum = hashlib.sha256(artifact_bytes).hexdigest()
    if not expected_checksum or expected_checksum != actual_checksum:
        raise ModelArtifactUnavailable("Candidate model artifact checksum is invalid")
    if not model.metrics_json or (
        float(model.metrics_json.get("holdout_accuracy", 0.0))
        < MINIMUM_ACTIVATION_ACCURACY
    ):
        raise ModelConfigurationError(
            "Model does not meet the minimum holdout accuracy for activation"
        )
    deployment = db.get(MLModelDeployment, (tenant_id, TASK_TYPE))
    previous_model_id = deployment.model_id if deployment is not None else None
    was_retired = model.status == "retired"
    if deployment is None:
        deployment = MLModelDeployment(
            tenant_id=tenant_id,
            task_type=TASK_TYPE,
            model_id=model.id,
        )
        db.add(deployment)
    else:
        deployment.model_id = model.id
    db.execute(
        MLModel.__table__.update()
        .where(
            MLModel.tenant_id == tenant_id,
            MLModel.task_type == TASK_TYPE,
        )
        .values(status="retired")
    )
    model.status = "active"
    from backend.app.audit.service import append_audit_event
    append_audit_event(
        db,
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        entity_type="ml_model",
        entity_id=model.id,
        event_type=(
            "ml_model_rollback"
            if previous_model_id is not None and previous_model_id != model.id
            and was_retired
            else "ml_model_activated"
        ),
        source="module_11",
        outcome="active",
        metadata={
            "model_version": model.version,
            "dataset_id": str(promotion.dataset_id),
            "previous_model_id": str(previous_model_id) if previous_model_id else None,
        },
    )
    db.commit()
    db.refresh(model)
    return model


def purchase_features(payload: dict) -> dict[str, str | float]:
    result: dict[str, str | float] = {}
    for key in PURCHASE_FEATURES:
        value = payload.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)):
            result[key] = float(value)
        elif isinstance(value, str) and value.strip():
            result[key] = value.strip()[:200]
    if not result:
        raise ModelConfigurationError(
            "Purchase request has no supported structured features"
        )
    return result


def predict_purchase_request(
    db: Session,
    tenant_id: UUID,
    request_id: UUID,
    workflow_run_id: UUID | None = None,
) -> tuple[BusinessRequest, MLPrediction, MLModel]:
    request = db.scalar(
        select(BusinessRequest).where(
            BusinessRequest.tenant_id == tenant_id,
            BusinessRequest.id == request_id,
        )
    )
    if request is None:
        raise BusinessRequestNotFound("Business request not found")
    if request.request_type != "purchase_request":
        raise ModelConfigurationError("Only purchase requests are supported")
    if workflow_run_id is not None:
        existing_prediction = db.scalar(
            select(MLPrediction).where(
                MLPrediction.tenant_id == tenant_id,
                MLPrediction.workflow_run_id == workflow_run_id,
            )
        )
        if existing_prediction is not None:
            if existing_prediction.request_id != request.id:
                raise ModelConfigurationError(
                    "Workflow prediction is linked to a different request"
                )
            if existing_prediction.created_at is None:
                raise ModelConfigurationError(
                    "Stored prediction has no timestamp"
                )
            existing_model = db.scalar(
                select(MLModel).where(
                    MLModel.tenant_id == tenant_id,
                    MLModel.id == existing_prediction.model_id,
                    MLModel.task_type == TASK_TYPE,
                )
            )
            if existing_model is None:
                raise ModelUnavailable("The workflow prediction model is unavailable")
            deployment = db.get(MLModelDeployment, (tenant_id, TASK_TYPE))
            if (
                deployment is None
                or deployment.model_id != existing_prediction.model_id
                or existing_model.status != "active"
            ):
                raise ModelUnavailable(
                    "The workflow prediction model is not actively deployed"
                )
            return request, existing_prediction, existing_model
    deployment = db.get(MLModelDeployment, (tenant_id, TASK_TYPE))
    if deployment is None:
        raise ModelUnavailable("No active purchase risk model is deployed")
    model = db.scalar(
        select(MLModel).where(
            MLModel.tenant_id == tenant_id,
            MLModel.id == deployment.model_id,
            MLModel.task_type == TASK_TYPE,
            MLModel.status == "active",
        )
    )
    if model is None:
        raise ModelUnavailable("The deployed purchase risk model is unavailable")
    expected_artifact_key = f"{tenant_id}/{model.id.hex}.joblib"
    if model.artifact_key != expected_artifact_key:
        raise ModelConfigurationError("Model artifact reference is invalid")
    try:
        artifact_bytes = _read_artifact(tenant_id, model.id)
    except (FileNotFoundError, ArtifactStorageError) as error:
        raise ModelArtifactUnavailable("The model artifact is missing") from error
    expected_checksum = (model.metadata_json or {}).get("artifact_sha256")
    if not expected_checksum or hashlib.sha256(artifact_bytes).hexdigest() != expected_checksum:
        raise ModelArtifactUnavailable("The model artifact checksum is invalid")
    try:
        pipeline = joblib.load(BytesIO(artifact_bytes))
    except (EOFError, ImportError, OSError, ValueError, pickle.UnpicklingError) as error:
        raise ModelArtifactUnavailable(
            "The model artifact could not be loaded"
        ) from error
    features = purchase_features(request.payload)
    probabilities = pipeline.predict_proba([features])[0]
    class_index = int(probabilities.argmax())
    prediction_label = str(pipeline.classes_[class_index])
    confidence = float(probabilities[class_index])
    if (
        prediction_label not in {"low", "elevated"}
        or not math.isfinite(confidence)
        or not 0 <= confidence <= 1
    ):
        raise ModelArtifactUnavailable("Model produced an invalid prediction")
    prediction = MLPrediction(
        tenant_id=tenant_id,
        request_id=request.id,
        workflow_run_id=workflow_run_id,
        payload_hash=canonical_decision_payload(request.payload),
        model_id=model.id,
        prediction=prediction_label,
        confidence=confidence,
        features_summary=features,
        created_at=datetime.now(timezone.utc),
        created_at_verified=True,
        created_at_provenance="application_prediction",
    )
    db.add(prediction)
    db.commit()
    db.refresh(prediction)
    return request, prediction, model
