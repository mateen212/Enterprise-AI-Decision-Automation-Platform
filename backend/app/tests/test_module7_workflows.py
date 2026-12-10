from concurrent.futures import ThreadPoolExecutor
import os
from urllib.parse import urlparse
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import MetaData, Table, create_engine, delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.db.base import Base
from backend.app.db.session import get_db
from backend.app.identity.dependencies import get_current_user
from backend.app.main import app
from backend.app.models import (
    AgentTask,
    AuditLog,
    BusinessRequest,
    RequestEvent,
    Tenant,
    User,
    WorkflowEvent,
    WorkflowRun,
)
from backend.app.workflows import service as workflow_service
from backend.app.workflows.service import (
    WorkflowConflict,
    cancel_purchase_workflow,
    create_purchase_workflow,
    get_workflow,
    list_workflow_events,
    list_workflow_tasks,
    retry_purchase_workflow,
    start_purchase_workflow,
)


@pytest.fixture
def workflow_db(monkeypatch):
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = session_factory()
    monkeypatch.setattr(workflow_service, "retrieve_chunks", lambda *args, **kwargs: [])
    try:
        yield db
    finally:
        app.dependency_overrides.clear()
        db.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


@pytest.fixture
def postgres_workflow_db(monkeypatch):
    value = os.environ.get("M3_TEST_DATABASE_URL")
    if not value:
        pytest.skip(
            "M3_TEST_DATABASE_URL must point to an isolated PostgreSQL test database"
        )
    parsed = urlparse(value)
    if (
        parsed.path.lstrip("/") != "m3_test"
        or not (parsed.hostname or "").startswith("m3-postgres-test-")
    ):
        pytest.fail(
            "Refusing PostgreSQL test target; it must use the dedicated m3_test "
            "database and isolated m3-postgres-test hostname"
        )
    database_url = value.replace("postgresql+psycopg://", "postgresql://", 1)
    engine = create_engine(database_url, pool_size=8, max_overflow=8)
    with engine.connect() as connection:
        current = connection.exec_driver_sql(
            "SELECT version_num FROM alembic_version"
        ).scalar_one()
    if current != "a73e91c5d042":
        engine.dispose()
        pytest.fail("Disposable PostgreSQL database must be migrated to Module 7 head")
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    tenant_ids = []
    try:
        yield session_factory, tenant_ids
    finally:
        if tenant_ids:
            with engine.begin() as connection:
                metadata = MetaData()
                for table_name in (
                    "workflow_events",
                    "agent_tasks",
                    "llm_analyses",
                    "ml_predictions",
                    "workflow_runs",
                    "request_events",
                    "audit_logs",
                    "business_requests",
                    "workflow_definitions",
                    "policies",
                    "knowledge_chunks",
                    "knowledge_documents",
                    "ml_model_deployments",
                    "ml_models",
                    "users",
                ):
                    table = Table(table_name, metadata, autoload_with=connection)
                    connection.execute(
                        delete(table).where(table.c.tenant_id.in_(tenant_ids))
                    )
                connection.execute(delete(Tenant).where(Tenant.id.in_(tenant_ids)))
        engine.dispose()


def create_purchase_request(db, *, tenant_id=None, user_id=None, payload=None):
    tenant_id = tenant_id or uuid4()
    user_id = user_id or uuid4()
    db.add(Tenant(id=tenant_id, name=f"Tenant {tenant_id}", status="active"))
    db.add(
        User(
            id=user_id,
            tenant_id=tenant_id,
            email=f"{user_id}@example.test",
            password_hash="test-only",
            status="active",
        )
    )
    db.flush()
    request = BusinessRequest(
        tenant_id=tenant_id,
        submitted_by=user_id,
        request_type="purchase_request",
        status="submitted",
        payload=payload
        or {
            "title": "Laptop",
            "description": "Replacement laptop for a new employee",
            "amount": 1500,
            "currency": "USD",
        },
    )
    db.add(request)
    db.commit()
    return tenant_id, user_id, request


def create_postgres_purchase_request(session_factory, cleanup_ids, label):
    tenant_id, user_id, request_id = uuid4(), uuid4(), uuid4()
    with session_factory() as db:
        db.add(Tenant(id=tenant_id, name=f"{label} {tenant_id}", status="active"))
        db.add(
            User(
                id=user_id,
                tenant_id=tenant_id,
                email=f"{user_id}@example.test",
                password_hash="test-only",
                status="active",
            )
        )
        db.flush()
        db.add(
            BusinessRequest(
                id=request_id,
                tenant_id=tenant_id,
                submitted_by=user_id,
                request_type="purchase_request",
                status="submitted",
                payload={
                    "title": "Laptop",
                    "description": "Replacement laptop for a new employee",
                    "amount": 1500,
                    "currency": "USD",
                },
            )
        )
        db.commit()
    cleanup_ids.append(tenant_id)
    return tenant_id, user_id, request_id


def test_workflow_start_is_idempotent_and_records_tenant_scoped_history(workflow_db):
    tenant_id, user_id, request = create_purchase_request(workflow_db)

    run, created = start_purchase_workflow(
        workflow_db,
        tenant_id,
        request.id,
        user_id,
    )
    duplicate, duplicate_created = start_purchase_workflow(
        workflow_db,
        tenant_id,
        request.id,
        user_id,
    )

    assert created is True
    assert duplicate_created is False
    assert duplicate.id == run.id
    assert run.status == "ready_for_decision"
    assert request.status == "in_review"
    assert workflow_db.scalar(
        select(func.count()).select_from(WorkflowRun)
    ) == 1
    assert workflow_db.scalar(
        select(func.count()).select_from(RequestEvent)
    ) == 1
    assert workflow_db.scalar(
        select(func.count()).select_from(AuditLog).where(
            AuditLog.entity_id == run.id
        )
    ) >= 2
    tasks = list_workflow_tasks(workflow_db, tenant_id, run.id)
    assert {task.task_type for task in tasks} == set(workflow_service.STEP_ORDER)
    assert all(task.status in {"completed", "skipped"} for task in tasks)
    events = list_workflow_events(workflow_db, tenant_id, run.id)
    assert [event.event_sequence for event in events] == list(
        range(1, len(events) + 1)
    )
    assert any(event.event_type == "module_8_handoff_ready" for event in events)
    assert workflow_db.scalar(select(func.count()).select_from(AgentTask)) == 6


def test_workflow_failure_is_review_required_and_retries_are_bounded(
    workflow_db,
    monkeypatch,
):
    tenant_id, user_id, request = create_purchase_request(workflow_db)

    def fail_model(*args, **kwargs):
        raise workflow_service.ModelArtifactUnavailable("private detail")

    monkeypatch.setattr(workflow_service, "predict_purchase_request", fail_model)
    run, created = start_purchase_workflow(
        workflow_db,
        tenant_id,
        request.id,
        user_id,
    )
    assert created
    assert run.status == "review_required"
    task = workflow_db.scalar(
        select(AgentTask).where(
            AgentTask.workflow_run_id == run.id,
            AgentTask.task_type == "ml_prediction",
        )
    )
    assert task.status == "failed"
    assert task.failure_reason == "model_artifact_unavailable"
    assert "private detail" not in task.failure_reason

    for expected_attempt in (2, 3):
        run = retry_purchase_workflow(
            workflow_db,
            tenant_id,
            run.id,
            user_id,
        )
        assert run.status == "review_required"
        workflow_db.refresh(task)
        assert task.attempt_count == expected_attempt
    with pytest.raises(WorkflowConflict, match="retry limit"):
        retry_purchase_workflow(workflow_db, tenant_id, run.id, user_id)
    assert workflow_db.scalar(
        select(func.count()).select_from(WorkflowRun).where(
            WorkflowRun.id == run.id
        )
    ) == 1


def test_invalid_request_fails_closed_without_decision(workflow_db):
    tenant_id, user_id, request = create_purchase_request(
        workflow_db,
        payload={
            "title": "Laptop",
            "description": "Replacement laptop",
            "amount": True,
        },
    )
    run, _ = start_purchase_workflow(
        workflow_db,
        tenant_id,
        request.id,
        user_id,
    )
    validation_task = workflow_db.scalar(
        select(AgentTask).where(
            AgentTask.workflow_run_id == run.id,
            AgentTask.task_type == "request_validation",
        )
    )
    assert run.status == "failed"
    assert validation_task.status == "failed"
    assert workflow_db.scalar(select(func.count()).select_from(WorkflowEvent)) >= 3


def test_cancellation_only_applies_before_handoff(workflow_db):
    tenant_id, user_id, request = create_purchase_request(workflow_db)
    run, created = create_purchase_workflow(
        workflow_db,
        tenant_id,
        request.id,
        user_id,
    )
    assert created and run.status == "queued"

    cancelled = cancel_purchase_workflow(
        workflow_db,
        tenant_id,
        run.id,
        user_id,
    )
    assert cancelled.status == "cancelled"
    with pytest.raises(WorkflowConflict, match="cancelled"):
        cancel_purchase_workflow(workflow_db, tenant_id, run.id, user_id)


def test_direct_workflow_start_rejects_inactive_actor(workflow_db):
    tenant_id, user_id, request = create_purchase_request(workflow_db)
    user = workflow_db.get(User, user_id)
    user.status = "disabled"
    workflow_db.commit()
    with pytest.raises(workflow_service.WorkflowForbidden, match="inactive"):
        start_purchase_workflow(
            workflow_db,
            tenant_id,
            request.id,
            user_id,
        )


def test_workflow_retrieval_is_tenant_scoped(workflow_db):
    tenant_id, user_id, request = create_purchase_request(workflow_db)
    run, _ = create_purchase_workflow(
        workflow_db,
        tenant_id,
        request.id,
        user_id,
    )
    other_tenant_id = uuid4()

    assert get_workflow(workflow_db, other_tenant_id, run.id) is None
    with pytest.raises(workflow_service.WorkflowNotFound):
        list_workflow_events(workflow_db, other_tenant_id, run.id)
    with pytest.raises(workflow_service.WorkflowNotFound):
        list_workflow_tasks(workflow_db, other_tenant_id, run.id)


def test_workflow_api_uses_authenticated_tenant_for_start_and_read(workflow_db):
    tenant_id, user_id, request = create_purchase_request(workflow_db)
    current_user = workflow_db.get(User, user_id)
    other_tenant_id, other_user_id, other_request = create_purchase_request(
        workflow_db
    )
    other_user = workflow_db.get(User, other_user_id)

    def override_db():
        yield workflow_db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = lambda: current_user
    client = TestClient(app)
    started = client.post(
        f"/api/v1/workflows/purchase-requests/{request.id}"
    )
    assert started.status_code == 201
    workflow_id = started.json()["id"]
    assert started.json()["tenant_id"] == str(tenant_id)

    status_response = client.get(f"/api/v1/workflows/{workflow_id}")
    assert status_response.status_code == 200
    assert status_response.json()["id"] == workflow_id
    assert client.get(f"/api/v1/workflows/{uuid4()}").status_code == 404

    repeated = client.post(
        f"/api/v1/workflows/purchase-requests/{request.id}"
    )
    assert repeated.status_code == 200
    assert repeated.json()["id"] == workflow_id

    app.dependency_overrides[get_current_user] = lambda: other_user
    assert client.get(f"/api/v1/workflows/{workflow_id}").status_code == 404
    assert client.get(
        f"/api/v1/workflows/{workflow_id}/events"
    ).status_code == 404
    assert client.get(
        f"/api/v1/workflows/{workflow_id}/tasks"
    ).status_code == 404
    assert client.post(
        f"/api/v1/workflows/purchase-requests/{request.id}"
    ).status_code == 404
    assert other_tenant_id != tenant_id
    assert other_request.tenant_id == other_tenant_id


def test_postgres_duplicate_start_and_tenant_isolation(
    postgres_workflow_db,
    monkeypatch,
):
    session_factory, cleanup_ids = postgres_workflow_db
    tenant_a, user_a, request_a = create_postgres_purchase_request(
        session_factory,
        cleanup_ids,
        "A",
    )
    tenant_b, user_b, request_b = create_postgres_purchase_request(
        session_factory,
        cleanup_ids,
        "B",
    )
    monkeypatch.setattr(workflow_service, "retrieve_chunks", lambda *args, **kwargs: [])

    with session_factory() as db:
        run, created = start_purchase_workflow(
            db,
            tenant_a,
            request_a,
            user_a,
        )
        duplicate, duplicate_created = start_purchase_workflow(
            db,
            tenant_a,
            request_a,
            user_a,
        )
        assert created and not duplicate_created
        assert duplicate.id == run.id
        assert get_workflow(db, tenant_b, run.id) is None
        with pytest.raises(workflow_service.WorkflowNotFound):
            list_workflow_events(db, tenant_b, run.id)
        with pytest.raises(workflow_service.WorkflowNotFound):
            list_workflow_tasks(db, tenant_b, run.id)
        assert get_workflow(db, tenant_b, request_b) is None


def test_postgres_concurrent_workflow_start_creates_one_run(
    postgres_workflow_db,
    monkeypatch,
):
    session_factory, cleanup_ids = postgres_workflow_db
    tenant_id, user_id, request_id = create_postgres_purchase_request(
        session_factory,
        cleanup_ids,
        "Concurrency",
    )
    monkeypatch.setattr(workflow_service, "retrieve_chunks", lambda *args, **kwargs: [])

    def start():
        with session_factory() as db:
            run, created = start_purchase_workflow(
                db,
                tenant_id,
                request_id,
                user_id,
            )
            return run.id, created

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: start(), range(2)))
    assert len({run_id for run_id, _ in results}) == 1
    assert sum(created for _, created in results) == 1
    with session_factory() as db:
        assert db.scalar(
            select(func.count()).select_from(WorkflowRun).where(
                WorkflowRun.tenant_id == tenant_id,
                WorkflowRun.request_id == request_id,
            )
        ) == 1


def test_postgres_handoff_event_failure_rolls_back_completion(
    postgres_workflow_db,
    monkeypatch,
):
    session_factory, cleanup_ids = postgres_workflow_db
    tenant_id, user_id, request_id = create_postgres_purchase_request(
        session_factory,
        cleanup_ids,
        "Rollback",
    )
    monkeypatch.setattr(workflow_service, "retrieve_chunks", lambda *args, **kwargs: [])
    engine = session_factory.kw["bind"]
    with engine.begin() as connection:
        connection.exec_driver_sql(
            """
            CREATE OR REPLACE FUNCTION reject_module7_handoff() RETURNS trigger AS $$
            BEGIN
                IF NEW.event_type = 'module_8_handoff_ready' THEN
                    RAISE EXCEPTION 'test-only handoff rejection'
                        USING ERRCODE = '23505';
                END IF;
                RETURN NEW;
            END;
            $$ LANGUAGE plpgsql
            """
        )
        connection.exec_driver_sql(
            """
            CREATE TRIGGER reject_module7_handoff
            BEFORE INSERT ON workflow_events
            FOR EACH ROW EXECUTE FUNCTION reject_module7_handoff()
            """
        )
    try:
        with session_factory() as db:
            with pytest.raises(IntegrityError):
                start_purchase_workflow(
                    db,
                    tenant_id,
                    request_id,
                    user_id,
                )
            db.rollback()
            run = db.scalar(
                select(WorkflowRun).where(
                    WorkflowRun.tenant_id == tenant_id,
                    WorkflowRun.request_id == request_id,
                )
            )
            assert run.status == "running"
            assert not db.scalar(
                select(WorkflowEvent.id).where(
                    WorkflowEvent.tenant_id == tenant_id,
                    WorkflowEvent.workflow_run_id == run.id,
                    WorkflowEvent.event_type == "module_8_handoff_ready",
                )
            )
    finally:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "DROP TRIGGER IF EXISTS reject_module7_handoff ON workflow_events"
            )
            connection.exec_driver_sql(
                "DROP FUNCTION IF EXISTS reject_module7_handoff()"
            )
