from datetime import datetime, timedelta, timezone
import os
from urllib.parse import urlparse
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.orm import Session

from backend.app.audit.service import append_audit_event, redact_metadata, request_timeline
from backend.app.db.session import get_db
from backend.app.identity.dependencies import get_current_tenant_id, get_current_user
from backend.app.main import app
from backend.app.ml.improvement import prepare_dataset
from backend.app.ml.improvement import resolve_model_promotion, train_and_evaluate_dataset, create_drift_report
from backend.app.ml.service import activate_purchase_model
from backend.app.models import (
    AuditLog,
    BusinessRequest,
    ModelDataset,
    ModelPromotionApproval,
    MLPrediction,
    MLModelDeployment,
    WorkflowRun,
    RequestEvent,
    Role,
    Tenant,
    User,
    UserRole,
    VerifiedFeedback,
)
from backend.app.monitoring.metrics import record_request, render_metrics


@pytest.fixture
def isolated_db():
    value = os.environ.get("M3_TEST_DATABASE_URL")
    if not value:
        pytest.skip("M3_TEST_DATABASE_URL must identify a disposable PostgreSQL database")
    parsed = urlparse(value)
    if parsed.path.lstrip("/") != "m3_test" or not (parsed.hostname or "").startswith("m3-postgres-test-"):
        pytest.fail("Refusing database target without isolated m3_test hostname guard")
    from sqlalchemy import create_engine
    engine = create_engine(value.replace("postgresql+psycopg://", "postgresql://", 1))
    connection = engine.connect()
    outer = connection.begin()
    revision = connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()
    if revision != "d2471c9e83aa":
        outer.rollback()
        connection.close()
        engine.dispose()
        pytest.fail("Disposable database is not at the current migration head")
    db = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield db
    finally:
        db.close()
        outer.rollback()
        connection.close()
        engine.dispose()


def _tenant_user(db, name, roles=()):
    tenant = Tenant(id=uuid4(), name=name, status="active")
    user = User(
        id=uuid4(), tenant_id=tenant.id, email=f"{uuid4()}@example.test",
        password_hash="test-only", status="active",
    )
    db.add_all([tenant, user])
    for role_name in roles:
        role = db.scalar(select(Role).where(Role.name == role_name))
        if role is None:
            role = Role(name=role_name)
            db.add(role)
            db.flush()
        db.add(UserRole(tenant_id=tenant.id, user_id=user.id, role_id=role.id))
    db.flush()
    return tenant, user


def test_audit_redacts_sensitive_keys_and_metrics_use_bounded_labels():
    safe = redact_metadata({
        "action_type": "purchase_order",
        "api_key": "must-not-escape",
        "payload": {"amount": 100},
        "password": "must-not-escape",
    })
    assert safe == {"action_type": "purchase_order"}
    record_request("GET", 200, 0.01)
    metrics = render_metrics()
    assert 'method="GET"' in metrics
    assert "tenant_id" not in metrics
    assert "request_id" not in metrics


def test_correlation_id_is_returned_and_readiness_hides_database_details():
    client = TestClient(app)
    response = client.get("/health", headers={"X-Correlation-ID": "request-demo-1"})
    assert response.status_code == 200
    assert response.headers["X-Correlation-ID"] == "request-demo-1"
    generated = client.get("/health", headers={"X-Correlation-ID": "x" * 101})
    assert generated.status_code == 200
    assert len(generated.headers["X-Correlation-ID"]) == 36

    class BrokenDatabase:
        def execute(self, _statement):
            raise SQLAlchemyError("private connection detail")

    app.dependency_overrides[get_db] = lambda: BrokenDatabase()
    try:
        unavailable = client.get("/health/ready")
        assert unavailable.status_code == 503
        assert unavailable.json() == {"detail": "Database unavailable"}
        assert "private connection detail" not in unavailable.text
    finally:
        app.dependency_overrides.clear()


def test_audit_api_role_tenant_filter_and_database_append_only(isolated_db):
    db = isolated_db
    tenant_a, user_a = _tenant_user(db, "audit-a", roles=("auditor",))
    _, ordinary_user = _tenant_user(db, "ordinary")
    tenant_b, user_b = _tenant_user(db, "audit-b", roles=("admin",))
    request_a = BusinessRequest(
        tenant_id=tenant_a.id, submitted_by=user_a.id, request_type="purchase_request",
        status="in_review", payload={"title": "A", "amount": 10},
    )
    db.add(request_a)
    db.flush()
    row = append_audit_event(
        db, tenant_id=tenant_a.id, actor_user_id=user_a.id,
        entity_type="business_request", entity_id=request_a.id,
        request_id=request_a.id, event_type="test_event", source="test",
        metadata={"action_type": "safe", "api_key": "never-return"},
    )
    db.add(AuditLog(
        tenant_id=tenant_b.id, actor_user_id=user_b.id,
        entity_type="business_request", entity_id=uuid4(),
        action="other_tenant_event", metadata_json={}, event_type="other_tenant_event",
        source="test", schema_version=1,
    ))
    db.flush()

    app.dependency_overrides[get_current_user] = lambda: user_a
    app.dependency_overrides[get_current_tenant_id] = lambda: tenant_a.id

    def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    try:
        client = TestClient(app)
        app.dependency_overrides[get_current_user] = lambda: ordinary_user
        assert client.get("/api/v1/audit").status_code == 403
        app.dependency_overrides[get_current_user] = lambda: user_a
        response = client.get("/api/v1/audit", params={"request_id": str(request_a.id)})
        assert response.status_code == 200
        values = response.json()["items"]
        assert len(values) == 1
        assert values[0]["tenant_id"] == str(tenant_a.id)
        assert values[0]["metadata"] == {"action_type": "safe"}
        paginated = client.get("/api/v1/audit", params={
            "actor_id": str(user_a.id), "limit": 1, "offset": 0,
        })
        assert paginated.status_code == 200
        assert len(paginated.json()["items"]) == 1
        assert client.get("/internal/metrics").status_code == 200
        assert client.get("/health/ready").status_code == 200
        assert client.get(f"/api/v1/audit/events/{row.id}").status_code == 200
        request_a.status = "approved"
        with pytest.raises(DBAPIError):
            db.execute(
                AuditLog.__table__.update().where(AuditLog.id == row.id).values(action="rewritten")
            )
        db.rollback()
    finally:
        app.dependency_overrides.clear()


def test_request_timeline_links_request_and_audit_history(isolated_db):
    db = isolated_db
    tenant, user = _tenant_user(db, "timeline")
    request = BusinessRequest(
        tenant_id=tenant.id, submitted_by=user.id, request_type="purchase_request",
        status="submitted", payload={"title": "Timeline", "amount": 50},
    )
    db.add(request)
    db.flush()
    db.add(RequestEvent(
        tenant_id=tenant.id, request_id=request.id, actor_user_id=user.id,
        event_type="submitted", event_data={"request_type": "purchase_request"},
        new_state="submitted",
    ))
    append_audit_event(
        db, tenant_id=tenant.id, actor_user_id=user.id,
        entity_type="business_request", entity_id=request.id,
        request_id=request.id, event_type="request_submitted", source="module_12",
    )
    db.flush()
    timeline = request_timeline(db, tenant.id, request.id)
    assert {item["event_type"] for item in timeline} >= {"submitted", "request_submitted"}
    assert all(item.get("tenant_id", str(tenant.id)) == str(tenant.id) for item in timeline)


def test_verified_feedback_dataset_is_tenant_scoped_grouped_and_reproducible(isolated_db):
    db = isolated_db
    tenant_a, user_a = _tenant_user(db, "dataset-a")
    tenant_b, user_b = _tenant_user(db, "dataset-b")
    created_at = datetime.now(timezone.utc) - timedelta(days=30)
    for index in range(20):
        tenant, user = (tenant_a, user_a) if index < 16 else (tenant_b, user_b)
        request = BusinessRequest(
            tenant_id=tenant.id, submitted_by=user.id, request_type="purchase_request",
            status="approved", payload={"amount": 100 + index, "department": f"team-{index}"},
            created_at=created_at + timedelta(minutes=index),
        )
        db.add(request)
        db.flush()
        db.add(VerifiedFeedback(
            tenant_id=tenant.id, request_id=request.id,
            label="low" if index % 2 == 0 else "elevated",
            provenance="human_verified", verified=True, verified_by=user.id,
            verified_at=created_at + timedelta(minutes=index),
        ))
    unverified = BusinessRequest(
        tenant_id=tenant_a.id, submitted_by=user_a.id,
        request_type="purchase_request", status="approved",
        payload={"amount": 9999, "department": "unverified"},
    )
    db.add(unverified)
    db.flush()
    db.add(VerifiedFeedback(
        tenant_id=tenant_a.id, request_id=unverified.id, label="elevated",
        provenance="human_verified", verified=False, verified_by=None,
        verified_at=None,
    ))
    duplicate = BusinessRequest(
        tenant_id=tenant_a.id, submitted_by=user_a.id,
        request_type="purchase_request", status="approved",
        payload={"amount": 100, "department": "team-0"},
    )
    db.add(duplicate)
    db.flush()
    db.add(VerifiedFeedback(
        tenant_id=tenant_a.id, request_id=duplicate.id, label="low",
        provenance="human_verified", verified=True, verified_by=user_a.id,
        verified_at=created_at + timedelta(hours=50),
    ))
    db.flush()
    dataset_a = prepare_dataset(db, tenant_a.id, user_a.id)
    dataset_b = prepare_dataset(db, tenant_a.id, user_a.id)
    assert dataset_a.row_count == 16
    assert dataset_a.snapshot_hash == dataset_b.snapshot_hash
    parts = dataset_a.snapshot_json
    ids = [{row["request_id"] for row in rows} for rows in parts.values()]
    assert ids[0].isdisjoint(ids[1]) and ids[0].isdisjoint(ids[2]) and ids[1].isdisjoint(ids[2])
    assert set(item["request_id"] for rows in parts.values() for item in rows) <= {
        str(row.id) for row in db.scalars(select(BusinessRequest).where(BusinessRequest.tenant_id == tenant_a.id)).all()
    }
    conflict = BusinessRequest(
        tenant_id=tenant_a.id, submitted_by=user_a.id,
        request_type="purchase_request", status="approved",
        payload={"amount": 100, "department": "team-0"},
    )
    db.add(conflict)
    db.flush()
    db.add(VerifiedFeedback(
        tenant_id=tenant_a.id, request_id=conflict.id, label="elevated",
        provenance="human_verified", verified=True, verified_by=user_a.id,
        verified_at=created_at + timedelta(hours=51),
    ))
    db.flush()
    with pytest.raises(ValueError, match="conflicting verified labels"):
        prepare_dataset(db, tenant_a.id, user_a.id)
    db.rollback()
    with pytest.raises(DBAPIError):
        db.execute(
            ModelDataset.__table__.update()
            .where(ModelDataset.id == dataset_a.id)
            .values(snapshot_hash="f" * 64)
        )
    db.rollback()


def test_candidate_training_requires_independent_approval_and_drift_never_deploys(isolated_db):
    db = isolated_db
    tenant, trainer = _tenant_user(db, "model-training")
    reviewer = User(
        id=uuid4(), tenant_id=tenant.id, email=f"{uuid4()}@example.test",
        password_hash="test-only", status="active",
    )
    db.add(reviewer)
    db.flush()
    created = datetime.now(timezone.utc) - timedelta(days=30)
    for index in range(24):
        label = "low" if index % 2 == 0 else "elevated"
        amount = 100 + index if label == "low" else 1000 + index
        request = BusinessRequest(
            tenant_id=tenant.id, submitted_by=trainer.id,
            request_type="purchase_request", status="approved",
            payload={"amount": amount, "department": f"d-{index}"},
        )
        db.add(request)
        db.flush()
        db.add(VerifiedFeedback(
            tenant_id=tenant.id, request_id=request.id, label=label,
            provenance="human_verified", verified=True, verified_by=reviewer.id,
            verified_at=created + timedelta(hours=index),
        ))
    db.flush()
    dataset = prepare_dataset(db, tenant.id, trainer.id)
    model, promotion, job = train_and_evaluate_dataset(db, tenant.id, trainer.id, dataset.id)
    assert job.status == "completed"
    assert promotion.status == "pending"
    assert model.status == "candidate"
    with pytest.raises(ValueError, match="cannot approve their own"):
        resolve_model_promotion(db, tenant.id, trainer.id, model.id, "approved")
    resolve_model_promotion(db, tenant.id, reviewer.id, model.id, "approved")
    active = activate_purchase_model(db, tenant.id, model.id, reviewer.id)
    assert active.status == "active"
    second_model, second_promotion, second_job = train_and_evaluate_dataset(
        db, tenant.id, trainer.id, dataset.id,
    )
    assert second_job.status == "completed"
    assert second_promotion.status == "pending"
    resolve_model_promotion(db, tenant.id, reviewer.id, second_model.id, "approved")
    activate_purchase_model(db, tenant.id, second_model.id, reviewer.id)
    assert db.get(MLModelDeployment, (tenant.id, "purchase_risk")).model_id == second_model.id
    rolled_back = activate_purchase_model(db, tenant.id, model.id, reviewer.id)
    assert rolled_back.id == active.id
    assert db.get(MLModelDeployment, (tenant.id, "purchase_risk")).model_id == active.id
    assert db.query(AuditLog).filter(
        AuditLog.tenant_id == tenant.id,
        AuditLog.event_type == "ml_model_rollback",
    ).count() == 1
    deployment_before = db.get(MLModelDeployment, (tenant.id, "purchase_risk")).model_id

    for index in range(6):
        request = BusinessRequest(
            tenant_id=tenant.id, submitted_by=trainer.id,
            request_type="purchase_request", status="submitted",
            payload={"amount": 40_000 + index, "department": f"drift-{index}"},
        )
        db.add(request)
        db.flush()
        db.add(MLPrediction(
            tenant_id=tenant.id, request_id=request.id, workflow_run_id=None,
            model_id=active.id, prediction="elevated", confidence=0.99,
            features_summary={}, payload_hash="0" * 64,
        ))
    db.flush()
    report = create_drift_report(db, tenant.id, trainer.id, active.id, threshold=0.001)
    assert report.recommendation == "investigate"
    assert db.get(MLModelDeployment, (tenant.id, "purchase_risk")).model_id == deployment_before



def test_dashboard_static_assets_are_served_same_origin():
    client = TestClient(app)
    page = client.get("/dashboard/")
    script = client.get("/dashboard/app.js")
    assert page.status_code == 200
    assert 'src="/dashboard/app.js?v=20261212-complaint-policy-put"' in page.text
    assert script.status_code == 200
    assert "Authorization" in script.text
    assert "reject_policy_conflicts:" in script.text
    assert "reject_conflicts:" not in script.text
