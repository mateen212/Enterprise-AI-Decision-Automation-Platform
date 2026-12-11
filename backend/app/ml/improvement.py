from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
from uuid import UUID, uuid4

import joblib
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score, precision_score, recall_score
from sklearn.model_selection import train_test_split
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.ml.schemas import PURCHASE_FEATURES
from backend.app.audit.service import append_audit_event
from backend.app.ml.service import train_purchase_model
from backend.app.core.config import get_settings
from backend.app.models import (
    BusinessRequest,
    MLModel,
    ModelDataset,
    ModelPromotionApproval,
    ModelTrainingJob,
    ModelDriftReport,
    MLPrediction,
    VerifiedFeedback,
)


class ImprovementConflict(ValueError):
    pass


def _features(payload: dict) -> dict:
    features = {}
    for key in PURCHASE_FEATURES:
        value = payload.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float, str)):
            features[key] = value
    if not features:
        raise ImprovementConflict("Verified request has no supported model features")
    return features


def prepare_dataset(db: Session, tenant_id: UUID, actor_id: UUID) -> ModelDataset:
    rows = db.execute(
        select(VerifiedFeedback, BusinessRequest)
        .join(BusinessRequest, (BusinessRequest.tenant_id == VerifiedFeedback.tenant_id)
              & (BusinessRequest.id == VerifiedFeedback.request_id))
        .where(VerifiedFeedback.tenant_id == tenant_id, VerifiedFeedback.verified.is_(True))
        .order_by(VerifiedFeedback.verified_at, VerifiedFeedback.request_id)
    ).all()
    examples = []
    seen_requests = set()
    seen_features = {}
    for feedback, request in rows:
        if feedback.request_id in seen_requests:
            continue
        example = {
            "request_id": str(feedback.request_id),
            "verified_at": feedback.verified_at.isoformat(),
            "features": _features(request.payload or {}),
            "label": feedback.label,
        }
        feature_hash = hashlib.sha256(json.dumps(
            example["features"], sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()).hexdigest()
        prior_label = seen_features.get(feature_hash)
        if prior_label is not None:
            if prior_label != example["label"]:
                raise ImprovementConflict("Identical feature records have conflicting verified labels")
            continue
        seen_requests.add(feedback.request_id)
        seen_features[feature_hash] = example["label"]
        examples.append(example)
    if len(examples) < 12:
        raise ImprovementConflict("At least 12 distinct verified requests are required")
    labels = Counter(item["label"] for item in examples)
    if set(labels) != {"low", "elevated"} or min(labels.values()) < 4:
        raise ImprovementConflict("Each label needs at least four verified requests")

    n = len(examples)
    train_end = int(n * 0.70)
    validation_end = int(n * 0.85)
    # Time-ordered split keeps later requests out of earlier training data.
    split = {
        "train": examples[:train_end],
        "validation": examples[train_end:validation_end],
        "test": examples[validation_end:],
    }
    if min(len(split["validation"]), len(split["test"])) < 2:
        raise ImprovementConflict("Dataset is too small for temporal validation and test sets")
    if len({item["request_id"] for part in split.values() for item in part}) != n:
        raise ImprovementConflict("Dataset split contains duplicate requests")
    canonical = json.dumps(split, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    dataset = ModelDataset(
        id=uuid4(),
        tenant_id=tenant_id,
        created_by=actor_id,
        version=f"purchase-risk-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}",
        snapshot_hash=hashlib.sha256(canonical.encode()).hexdigest(),
        row_count=n,
        train_count=len(split["train"]),
        validation_count=len(split["validation"]),
        test_count=len(split["test"]),
        snapshot_json=split,
    )
    db.add(dataset)
    db.flush()
    append_audit_event(
        db,
        tenant_id=tenant_id,
        actor_user_id=actor_id,
        entity_type="model_dataset",
        entity_id=dataset.id,
        event_type="model_dataset_created",
        source="module_11",
        outcome="created",
        metadata={
            "snapshot_hash": dataset.snapshot_hash,
            "row_count": dataset.row_count,
            "train_count": dataset.train_count,
            "validation_count": dataset.validation_count,
            "test_count": dataset.test_count,
        },
    )
    db.commit()
    db.refresh(dataset)
    return dataset


def create_synthetic_bootstrap_candidate(
    db: Session,
    tenant_id: UUID,
    actor_id: UUID,
    examples: list[dict],
) -> tuple[ModelDataset, MLModel, ModelPromotionApproval, ModelTrainingJob]:
    """Train a local-only initial candidate from explicitly synthetic examples.

    This path preserves the normal independent promotion and explicit activation
    gates. It is intentionally unavailable as a general training shortcut.
    """
    labels = [item.get("label") for item in examples]
    distribution = Counter(labels)
    if set(distribution) != {"low", "elevated"} or min(distribution.values()) < 20:
        raise ImprovementConflict(
            "Synthetic bootstrap requires at least 20 examples for each label"
        )
    canonical = json.dumps(
        examples,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )
    train_rows, remainder = train_test_split(
        examples,
        test_size=0.4,
        random_state=42,
        stratify=labels,
    )
    remainder_labels = [item["label"] for item in remainder]
    validation_rows, test_rows = train_test_split(
        remainder,
        test_size=0.5,
        random_state=43,
        stratify=remainder_labels,
    )
    now = datetime.now(timezone.utc)
    dataset = ModelDataset(
        id=uuid4(),
        tenant_id=tenant_id,
        created_by=actor_id,
        version=f"synthetic-bootstrap-{uuid4().hex[:12]}",
        snapshot_hash=hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        row_count=len(examples),
        train_count=len(train_rows),
        validation_count=len(validation_rows),
        test_count=len(test_rows),
        snapshot_json={
            "source": "synthetic_demo",
            "provenance_note": "Synthetic demonstration data; not real business outcomes.",
            "label_distribution": dict(distribution),
            "train": train_rows,
            "validation": validation_rows,
            "test": test_rows,
        },
        created_at=now,
    )
    db.add(dataset)
    db.flush()
    append_audit_event(
        db,
        tenant_id=tenant_id,
        actor_user_id=actor_id,
        entity_type="model_dataset",
        entity_id=dataset.id,
        event_type="synthetic_model_bootstrap_dataset_created",
        source="module_11_initial_model_bootstrap",
        outcome="synthetic_demo",
        metadata={
            "snapshot_hash": dataset.snapshot_hash,
            "row_count": dataset.row_count,
            "label_distribution": dict(distribution),
        },
    )
    db.commit()
    db.refresh(dataset)
    model, promotion, job = train_and_evaluate_dataset(
        db, tenant_id, actor_id, dataset.id
    )
    model.metadata_json = {
        **(model.metadata_json or {}),
        "data_provenance": "synthetic_demo",
        "real_world_performance_claim": False,
    }
    db.commit()
    db.refresh(model)
    return dataset, model, promotion, job


def train_and_evaluate_dataset(
    db: Session,
    tenant_id: UUID,
    actor_id: UUID,
    dataset_id: UUID,
) -> tuple[MLModel, ModelPromotionApproval, ModelTrainingJob]:
    dataset = db.scalar(select(ModelDataset).where(
        ModelDataset.tenant_id == tenant_id,
        ModelDataset.id == dataset_id,
    ))
    if dataset is None:
        raise ImprovementConflict("Dataset not found")
    split = dataset.snapshot_json
    train_rows = split.get("train", [])
    train_labels = Counter(item.get("label") for item in train_rows)
    if set(train_labels) != {"low", "elevated"} or min(train_labels.values()) < 2:
        raise ImprovementConflict("Training split must contain at least two examples per label")
    job = ModelTrainingJob(
        tenant_id=tenant_id,
        dataset_id=dataset.id,
        requested_by=actor_id,
        status="running",
        configuration_json={"algorithm": "DictVectorizer+LogisticRegression", "random_state": 42},
        started_at=datetime.now(timezone.utc),
    )
    db.add(job)
    db.commit()
    try:
        model = train_purchase_model(
            db,
            tenant_id,
            [{"features": item["features"], "label": item["label"]} for item in train_rows],
        )
        artifact_root = Path(get_settings().model_artifact_root).resolve()
        artifact_path = artifact_root / str(tenant_id) / f"{model.id.hex}.joblib"
        pipeline = joblib.load(artifact_path)

        def metrics(rows):
            truth = [item["label"] for item in rows]
            predicted = [str(value) for value in pipeline.predict([item["features"] for item in rows])]
            return {
                "accuracy": float(accuracy_score(truth, predicted)),
                "macro_precision": float(precision_score(truth, predicted, average="macro", zero_division=0)),
                "macro_recall": float(recall_score(truth, predicted, average="macro", zero_division=0)),
                "macro_f1": float(f1_score(truth, predicted, average="macro", zero_division=0)),
                "confusion_matrix_labels": ["low", "elevated"],
                "confusion_matrix": confusion_matrix(truth, predicted, labels=["low", "elevated"]).tolist(),
                "samples": len(rows),
            }

        validation_metrics = metrics(split["validation"])
        test_metrics = metrics(split["test"])
        evaluation = {
            "dataset_id": str(dataset.id),
            "dataset_hash": dataset.snapshot_hash,
            "validation": validation_metrics,
            "test": test_metrics,
            "meets_minimum": test_metrics["accuracy"] >= 0.6,
            "split_strategy": "time_ordered_group_by_request",
        }
        model.training_data_hash = dataset.snapshot_hash
        model.metrics_json = {**(model.metrics_json or {}), "controlled_evaluation": evaluation}
        approval = ModelPromotionApproval(
            tenant_id=tenant_id,
            model_id=model.id,
            dataset_id=dataset.id,
            requested_by=actor_id,
            status="pending" if evaluation["meets_minimum"] else "rejected",
            evaluation_json=evaluation,
            resolved_at=None if evaluation["meets_minimum"] else datetime.now(timezone.utc),
        )
        job.model_id = model.id
        job.status = "completed"
        job.completed_at = datetime.now(timezone.utc)
        db.add(approval)
        append_audit_event(
            db,
            tenant_id=tenant_id,
            actor_user_id=actor_id,
            entity_type="ml_model",
            entity_id=model.id,
            event_type="ml_candidate_evaluated",
            source="module_11",
            outcome=approval.status,
            metadata={"dataset_id": str(dataset.id), "test_accuracy": test_metrics["accuracy"]},
        )
        db.commit()
    except Exception as error:
        db.rollback()
        job = db.get(ModelTrainingJob, job.id)
        if job is not None:
            job.status = "failed"
            job.error_category = type(error).__name__[:80]
            job.completed_at = datetime.now(timezone.utc)
            db.commit()
        raise
    db.refresh(model)
    db.refresh(approval)
    db.refresh(job)
    return model, approval, job


def resolve_model_promotion(
    db: Session,
    tenant_id: UUID,
    actor_id: UUID,
    model_id: UUID,
    decision: str,
) -> ModelPromotionApproval:
    if decision not in {"approved", "rejected"}:
        raise ImprovementConflict("Promotion decision must be approved or rejected")
    approval = db.scalar(select(ModelPromotionApproval).where(
        ModelPromotionApproval.tenant_id == tenant_id,
        ModelPromotionApproval.model_id == model_id,
    ).with_for_update())
    if approval is None:
        raise ImprovementConflict("Promotion review not found")
    if approval.status != "pending":
        raise ImprovementConflict("Promotion review is already resolved")
    if approval.requested_by == actor_id:
        raise ImprovementConflict("The model trainer cannot approve their own candidate")
    if decision == "approved" and not approval.evaluation_json.get("meets_minimum"):
        raise ImprovementConflict("Candidate did not meet the evaluation threshold")
    approval.status = decision
    approval.resolved_by = actor_id
    approval.resolved_at = datetime.now(timezone.utc)
    model = db.scalar(select(MLModel).where(
        MLModel.tenant_id == tenant_id,
        MLModel.id == model_id,
    ).with_for_update())
    if model is None:
        raise ImprovementConflict("Candidate model not found")
    model.status = "approved" if decision == "approved" else "rejected"
    append_audit_event(
        db,
        tenant_id=tenant_id,
        actor_user_id=actor_id,
        entity_type="ml_model",
        entity_id=model_id,
        event_type="ml_promotion_review_resolved",
        source="module_11",
        outcome=decision,
        metadata={"approval_id": str(approval.id)},
    )
    db.commit()
    db.refresh(approval)
    return approval


def create_drift_report(
    db: Session,
    tenant_id: UUID,
    actor_id: UUID,
    model_id: UUID,
    threshold: float,
) -> ModelDriftReport:
    model = db.scalar(select(MLModel).where(
        MLModel.tenant_id == tenant_id,
        MLModel.id == model_id,
    ))
    if model is None:
        raise ImprovementConflict("Model not found")
    baseline = (model.metadata_json or {}).get("label_distribution")
    if not isinstance(baseline, dict) or not baseline or sum(baseline.values()) <= 0:
        raise ImprovementConflict("Model has no baseline prediction distribution")
    predictions = db.scalars(select(MLPrediction).where(
        MLPrediction.tenant_id == tenant_id,
        MLPrediction.model_id == model_id,
    ).order_by(MLPrediction.created_at.desc()).limit(200)).all()
    if not predictions:
        raise ImprovementConflict("No predictions are available for drift comparison")
    observed = Counter(row.prediction for row in predictions)
    classes = sorted(set(baseline) | set(observed))
    base_total = sum(float(baseline.get(label, 0)) for label in classes)
    sample_total = len(predictions)
    epsilon = 1e-6
    psi = 0.0
    normalized_baseline = {}
    normalized_observed = {}
    for label in classes:
        expected = max(float(baseline.get(label, 0)) / base_total, epsilon)
        actual = max(float(observed.get(label, 0)) / sample_total, epsilon)
        normalized_baseline[label] = expected
        normalized_observed[label] = actual
        psi += (actual - expected) * math.log(actual / expected)
    recommendation = "investigate" if psi >= threshold else "no_action"
    report = ModelDriftReport(
        id=uuid4(),
        tenant_id=tenant_id,
        model_id=model_id,
        created_by=actor_id,
        observed_count=sample_total,
        baseline_distribution=normalized_baseline,
        observed_distribution=normalized_observed,
        psi=psi,
        threshold=threshold,
        recommendation=recommendation,
    )
    db.add(report)
    append_audit_event(
        db,
        tenant_id=tenant_id,
        actor_user_id=actor_id,
        entity_type="ml_model",
        entity_id=model_id,
        event_type="model_drift_check_completed",
        source="module_11",
        outcome=recommendation,
        metadata={"report_id": str(report.id), "observed_count": sample_total},
    )
    db.commit()
    db.refresh(report)
    return report
