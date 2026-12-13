from concurrent.futures import ThreadPoolExecutor
import os
from types import SimpleNamespace
from urllib.parse import urlparse
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import MetaData, Table, create_engine, delete, func, select
from sqlalchemy.orm import sessionmaker

from backend.app.knowledge import service as knowledge_service
from backend.app.knowledge.service import ingest_document, retrieve_chunks
from backend.app.knowledge.storage import LocalKnowledgeStorage
from backend.app.db.session import get_db
from backend.app.identity.dependencies import (
    get_current_tenant_id,
    get_current_user,
)
from backend.app.main import app
from backend.app.llm.service import (
    analyze_purchase_request,
    BusinessRequestNotFound,
)
from backend.app.ml import service as ml_service
from backend.app.ml.service import (
    ModelUnavailable,
    activate_purchase_model,
    predict_purchase_request,
    train_purchase_model,
)
from backend.app.models import (
    BusinessRequest,
    KnowledgeChunk,
    KnowledgeDocument,
    LLMAnalysis,
    MLModel,
    MLModelDeployment,
    ModelPromotionApproval,
    RequestEvent,
    Tenant,
    User,
)


@pytest.fixture
def postgres_context(tmp_path, monkeypatch):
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
    engine = create_engine(database_url, pool_size=5, max_overflow=5)
    with engine.connect() as connection:
        current = connection.exec_driver_sql(
            "SELECT version_num FROM alembic_version"
        ).scalar_one()
    if current != "d2471c9e83aa":
        engine.dispose()
        pytest.fail("Disposable PostgreSQL database must be migrated to current migration head")
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    tenant_ids: list[UUID] = []
    artifact_root = tmp_path / "artifacts"
    monkeypatch.setattr(
        ml_service,
        "_artifact_path",
        lambda tenant_id, model_id: (
            artifact_root / str(tenant_id) / f"{model_id.hex}.joblib"
        ),
    )
    try:
        yield session_factory, tenant_ids
    finally:
        if tenant_ids:
            with engine.begin() as connection:
                metadata = MetaData()
                for table_name in (
                    "llm_analyses", "ml_predictions", "ml_model_deployments",
                    "knowledge_chunks", "knowledge_documents", "business_requests", "ml_models",
                ):
                    table = Table(table_name, metadata, autoload_with=connection)
                    connection.execute(delete(table).where(table.c.tenant_id.in_(tenant_ids)))
                # Audit rows and users are removed by the tenant's FK cascade.
                connection.execute(delete(Tenant).where(Tenant.id.in_(tenant_ids)))
        engine.dispose()


def create_tenant_user(session_factory, cleanup_ids, label):
    tenant_id = uuid4()
    user_id = uuid4()
    with session_factory() as db:
        db.add(
            Tenant(
                id=tenant_id,
                name=f"{label} {tenant_id}",
                status="active",
            )
        )
        db.add(
            User(
                id=user_id,
                tenant_id=tenant_id,
                email=f"{tenant_id}@example.test",
                password_hash="test-only",
                status="active",
            )
        )
        db.commit()
    cleanup_ids.append(tenant_id)
    return tenant_id, user_id


def purchase_training_examples():
    amounts = [
        100, 150, 200, 250, 300, 350, 400, 450,
        1200, 1300, 1400, 1500, 1600, 1700, 1800, 1900,
    ]
    return [
        {
            "features": {"amount": amount, "category": "computer"},
            "label": "low" if amount < 500 else "elevated",
        }
        for amount in amounts
    ]


class CitedProvider:
    name = "test-provider"
    model_name = "test-model"

    def __init__(self, chunk_id, quote):
        self.chunk_id = str(chunk_id)
        self.quote = quote

    def analyze(self, request_data):
        return {
            "summary": "The submitted purchase should receive a human review.",
            "risk_level": "medium",
            "policy_alignment": "aligned",
            "requires_human_review": True,
            "evidence": [
                {"chunk_id": self.chunk_id, "quote": self.quote},
            ],
        }


def test_postgres_vector_search_is_tenant_scoped(postgres_context, monkeypatch):
    session_factory, cleanup_ids = postgres_context
    tenant_a, _ = create_tenant_user(session_factory, cleanup_ids, "A")
    tenant_b, _ = create_tenant_user(session_factory, cleanup_ids, "B")
    with session_factory() as db:
        for tenant_id, title, vector in (
            (tenant_a, "Tenant A policy", [1.0] + [0.0] * 383),
            (tenant_b, "Tenant B private policy", [0.0, 1.0] + [0.0] * 382),
        ):
            document = KnowledgeDocument(
                tenant_id=tenant_id,
                title=title,
                version="v1",
                status="indexed",
                embedding_model="integration-test",
            )
            db.add(document)
            db.flush()
            db.add(
                KnowledgeChunk(
                    tenant_id=tenant_id,
                    document_id=document.id,
                    chunk_reference=f"{document.id.hex}:0",
                    chunk_index=0,
                    content=f"Private text for {title}",
                    embedding=vector,
                )
            )
        inactive_document = KnowledgeDocument(
            tenant_id=tenant_a,
            title="Inactive policy",
            version="v1",
            status="inactive",
            embedding_model="integration-test",
        )
        db.add(inactive_document)
        db.flush()
        db.add(
            KnowledgeChunk(
                tenant_id=tenant_a,
                document_id=inactive_document.id,
                chunk_reference=f"{inactive_document.id.hex}:0",
                chunk_index=0,
                content="This inactive policy must not be returned.",
                embedding=[1.0] + [0.0] * 383,
            )
        )
        db.commit()

        monkeypatch.setattr(
            knowledge_service,
            "embed_texts",
            lambda texts: [[1.0] + [0.0] * 383 for _ in texts],
        )
        results = retrieve_chunks(db, tenant_a, "purchase policy", limit=5)
        assert results
        assert {item["title"] for item in results} == {"Tenant A policy"}


def test_postgres_rag_uses_real_local_embeddings_and_tenant_filter(postgres_context):
    """Exercise the real cached encoder and pgvector cosine search together."""
    session_factory, cleanup_ids = postgres_context
    tenant_a, _ = create_tenant_user(session_factory, cleanup_ids, "RAG A")
    tenant_b, _ = create_tenant_user(session_factory, cleanup_ids, "RAG B")
    own_text = (
        "Procurement policy requires independent manager approval for purchases "
        "above the approved department threshold."
    )
    foreign_text = (
        "Confidential tenant B policy: payroll changes require a private review."
    )
    own_vector, foreign_vector = knowledge_service.embed_texts(
        [own_text, foreign_text]
    )
    with session_factory() as db:
        own_document = KnowledgeDocument(
            tenant_id=tenant_a,
            title="Tenant A procurement policy",
            version="v1",
            status="indexed",
            embedding_model="sentence-transformers/all-MiniLM-L6-v2",
        )
        foreign_document = KnowledgeDocument(
            tenant_id=tenant_b,
            title="Tenant B private policy",
            version="v1",
            status="indexed",
            embedding_model="sentence-transformers/all-MiniLM-L6-v2",
        )
        db.add_all([own_document, foreign_document])
        db.flush()
        db.add_all(
            [
                KnowledgeChunk(
                    tenant_id=tenant_a,
                    document_id=own_document.id,
                    chunk_reference=f"{own_document.id.hex}:0",
                    chunk_index=0,
                    content_hash="a" * 64,
                    content=own_text,
                    embedding=own_vector,
                ),
                KnowledgeChunk(
                    tenant_id=tenant_b,
                    document_id=foreign_document.id,
                    chunk_reference=f"{foreign_document.id.hex}:0",
                    chunk_index=0,
                    content_hash="b" * 64,
                    content=foreign_text,
                    embedding=foreign_vector,
                ),
            ]
        )
        db.commit()
        results = knowledge_service.retrieve_chunks(
            db,
            tenant_a,
            "manager approval procurement purchase threshold",
            limit=5,
        )

    assert results
    assert all(row["document_id"] == own_document.id for row in results)
    assert results[0]["title"] == "Tenant A procurement policy"
    assert results[0]["similarity"] > 0.5


def test_postgres_document_ingestion_persists_parent_before_chunks(
    postgres_context,
    monkeypatch,
    tmp_path,
):
    session_factory, cleanup_ids = postgres_context
    tenant_id, _ = create_tenant_user(session_factory, cleanup_ids, "ingestion")
    monkeypatch.setattr(
        knowledge_service,
        "embed_texts",
        lambda texts: [[1.0] + [0.0] * 383 for _ in texts],
    )
    monkeypatch.setattr(
        knowledge_service,
        "get_settings",
        lambda: SimpleNamespace(embedding_model_name="integration-test"),
    )

    with session_factory() as db:
        document = ingest_document(
            db,
            tenant_id,
            "Synthetic procurement policy",
            "test-v1",
            "policy.txt",
            b"Synthetic purchases require review under the active policy.",
            LocalKnowledgeStorage(str(tmp_path)),
        )
        chunks = db.scalars(
            select(KnowledgeChunk).where(
                KnowledgeChunk.tenant_id == tenant_id,
                KnowledgeChunk.document_id == document.id,
            )
        ).all()

    assert document.status == "indexed"
    assert len(chunks) == 1
    assert chunks[0].content == (
        "Synthetic purchases require review under the active policy."
    )
    assert (tmp_path / str(tenant_id) / f"{document.id.hex}.bin").read_bytes() == (
        b"Synthetic purchases require review under the active policy."
    )


def test_postgres_model_prediction_and_analysis_are_tenant_scoped(
    postgres_context,
    monkeypatch,
):
    session_factory, cleanup_ids = postgres_context
    tenant_a, user_a = create_tenant_user(session_factory, cleanup_ids, "A")
    tenant_b, user_b = create_tenant_user(session_factory, cleanup_ids, "B")

    with session_factory() as db:
        model = train_purchase_model(
            db,
            tenant_a,
            purchase_training_examples(),
        )
        db.add(ModelPromotionApproval(
            tenant_id=tenant_a,
            model_id=model.id,
            requested_by=user_a,
            resolved_by=user_a,
            status="approved",
            evaluation_json={"meets_minimum": True},
        ))
        db.commit()
        activate_purchase_model(db, tenant_a, model.id)
        request_b = BusinessRequest(
            tenant_id=tenant_b,
            submitted_by=user_b,
            request_type="purchase_request",
            status="submitted",
            payload={
                "title": "Laptop",
                "description": "Replacement laptop",
                "amount": 1600,
                "category": "computer",
            },
        )
        document = KnowledgeDocument(
            tenant_id=tenant_a,
            title="Procurement policy",
            version="v1",
            status="indexed",
            embedding_model="integration-test",
        )
        db.add_all([request_b, document])
        db.flush()
        chunk = KnowledgeChunk(
            tenant_id=tenant_a,
            document_id=document.id,
            chunk_reference=f"{document.id.hex}:0",
            chunk_index=0,
            content="Purchases over 1000 require human review.",
            embedding=[1.0] + [0.0] * 383,
        )
        db.add(chunk)
        db.commit()
        document_id = document.id
        chunk_id = chunk.id
        request_b_id = request_b.id
        model_id = model.id

    def override_get_db():
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=user_a,
        tenant_id=tenant_a,
    )
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/requests",
                json={
                    "request_type": "purchase",
                    "payload": {
                        "title": "Laptop",
                        "description": "Replacement laptop",
                        "amount": 1600,
                        "currency": "USD",
                        "category": "computer",
                    },
                },
            )
        assert response.status_code == 201
        assert response.json()["request_type"] == "purchase_request"
        request_a_id = UUID(response.json()["id"])
    finally:
        app.dependency_overrides.clear()

    monkeypatch.setattr(
        knowledge_service,
        "embed_texts",
        lambda texts: [[1.0] + [0.0] * 383 for _ in texts],
    )
    with session_factory() as db:
        request_a = db.get(BusinessRequest, request_a_id)
        request_b = db.get(BusinessRequest, request_b_id)
        assert request_a is not None
        assert request_b is not None
        assert db.scalar(
            select(RequestEvent.id).where(
                RequestEvent.tenant_id == tenant_a,
                RequestEvent.request_id == request_a_id,
                RequestEvent.event_type == "submitted",
            )
        ) is not None
        _, prediction, used_model = predict_purchase_request(
            db,
            tenant_a,
            request_a_id,
        )
        assert used_model.id == model_id
        assert prediction.tenant_id == tenant_a
        with pytest.raises(ModelUnavailable):
            predict_purchase_request(db, tenant_b, request_b_id)

        analysis = analyze_purchase_request(
            db,
            tenant_a,
            request_a_id,
            CitedProvider(
                chunk_id,
                "Purchases over 1000 require human review.",
            ),
        )
        assert analysis.tenant_id == tenant_a
        assert analysis.request_id == request_a_id
        assert analysis.result_json["evidence"][0]["document_id"] == str(document_id)
        analysis_id = analysis.id
        with pytest.raises(BusinessRequestNotFound):
            analyze_purchase_request(
                db,
                tenant_b,
                request_a_id,
                CitedProvider(
                    chunk_id,
                    "Purchases over 1000 require human review.",
                ),
            )
        assert db.scalar(
            select(LLMAnalysis.id).where(
                LLMAnalysis.tenant_id == tenant_b,
                LLMAnalysis.id == analysis.id,
            )
        ) is None

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_tenant_id] = lambda: tenant_b
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=user_b, tenant_id=tenant_b
    )
    try:
        with TestClient(app) as client:
            assert client.get(
                f"/api/v1/knowledge/documents/{document_id}"
            ).status_code == 404
            assert client.get(
                f"/api/v1/requests/{request_a_id}"
            ).status_code == 404
            assert client.get(
                "/api/v1/ml/purchase-risk/models"
            ).status_code == 403
            assert client.post(
                f"/api/v1/ml/purchase-risk/requests/{request_a_id}/predict"
            ).status_code == 404
            assert client.get(
                f"/api/v1/analysis/{analysis_id}"
            ).status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_postgres_concurrent_model_activation_keeps_one_deployment(
    postgres_context,
):
    session_factory, cleanup_ids = postgres_context
    tenant_id, user_id = create_tenant_user(session_factory, cleanup_ids, "Concurrent")
    with session_factory() as db:
        first = train_purchase_model(
            db,
            tenant_id,
            purchase_training_examples(),
        )
        second = train_purchase_model(
            db,
            tenant_id,
            purchase_training_examples(),
        )
        for model in (first, second):
            db.add(ModelPromotionApproval(
                tenant_id=tenant_id,
                model_id=model.id,
                requested_by=user_id,
                resolved_by=user_id,
                status="approved",
                evaluation_json={"meets_minimum": True},
            ))
        db.commit()
        model_ids = [first.id, second.id]

    def activate(model_id):
        with session_factory() as db:
            activate_purchase_model(db, tenant_id, model_id)

    with ThreadPoolExecutor(max_workers=2) as executor:
        list(executor.map(activate, model_ids))

    with session_factory() as db:
        active_models = db.scalar(
            select(func.count())
            .select_from(MLModel)
            .where(
                MLModel.tenant_id == tenant_id,
                MLModel.task_type == "purchase_risk",
                MLModel.status == "active",
            )
        )
        deployment_count = db.scalar(
            select(func.count())
            .select_from(MLModelDeployment)
            .where(
                MLModelDeployment.tenant_id == tenant_id,
                MLModelDeployment.task_type == "purchase_risk",
            )
        )
        assert active_models == 1
        assert deployment_count == 1
