from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from pydantic import ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.db.base import Base
from backend.app.db.session import get_db
from backend.app.identity.dependencies import get_current_tenant_id, get_current_user
from backend.app.knowledge import service as knowledge_service
from backend.app.knowledge.service import (
    DocumentProcessingError,
    KnowledgeSearchUnavailable,
    chunk_text,
    ingest_document,
    parse_document,
)
from backend.app.knowledge.storage import (
    KnowledgeObject,
    KnowledgeStorageUnavailable,
    LocalKnowledgeStorage,
    S3KnowledgeStorage,
)
from backend.app.llm.provider import BedrockProvider, LLMProviderError, OllamaProvider
from backend.app.llm.service import (
    AnalysisUnavailable,
    analyze_purchase_request,
)
from backend.app.ml.improvement import (
    ImprovementConflict,
    create_synthetic_bootstrap_candidate,
    resolve_model_promotion,
)
from backend.app.api.routes.requests import PurchaseRequestCreate
from backend.app.main import app
from backend.app.ml import service as ml_service
from backend.app.ml.schemas import TrainingExample
from backend.app.ml.artifact_storage import (
    ArtifactStorageError,
    S3ModelArtifactStorage,
)
from backend.app.ml.service import (
    ModelArtifactUnavailable,
    activate_purchase_model,
    predict_purchase_request,
    train_purchase_model,
)
from backend.app.models import (
    BusinessRequest,
    KnowledgeChunk,
    KnowledgeDocument,
    LLMAnalysis,
    MLPrediction,
    MLModel,
    ModelPromotionApproval,
    KnowledgeDocument,
    Role,
    Tenant,
    User,
    UserRole,
)


@pytest.fixture
def db_session():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = session_factory()
    try:
        yield db
    finally:
        db.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def create_tenant_user(db, tenant_id=None):
    tenant_id = tenant_id or uuid4()
    user_id = uuid4()
    db.add(
        Tenant(
            id=tenant_id,
            name=f"Test tenant {tenant_id}",
            status="active",
        )
    )
    db.add(
        User(
            id=user_id,
            tenant_id=tenant_id,
            email=f"{user_id}@example.test",
            password_hash="test-only",
            status="active",
        )
    )
    db.commit()
    return tenant_id, user_id


def test_txt_parsing_and_chunking_are_deterministic():
    text = "First paragraph.\r\n" + ("A policy sentence. " * 120)
    parsed = parse_document("policy.txt", text.encode("utf-8"))
    assert "\r" not in parsed
    assert chunk_text(parsed) == chunk_text(parsed)
    assert all(0 < len(chunk) <= knowledge_service.CHUNK_SIZE for chunk in chunk_text(parsed))
    with pytest.raises(DocumentProcessingError):
        parse_document("policy.csv", b"not supported")


def test_text_pdf_extraction():
    writer = PdfWriter()
    page = writer.add_blank_page(width=200, height=100)
    font = writer._add_object(
        DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject(
                {NameObject("/F1"): font}
            )
        }
    )
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 10 50 Td (Purchases need review) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(stream)
    content = BytesIO()
    writer.write(content)
    assert "Purchases need review" in parse_document(
        "policy.pdf",
        content.getvalue(),
    )


def test_local_storage_uses_tenant_and_document_ids(tmp_path):
    storage = LocalKnowledgeStorage(str(tmp_path))
    tenant_id, document_id = uuid4(), uuid4()
    storage.put(tenant_id, document_id, b"private policy")
    path = tmp_path / str(tenant_id) / f"{document_id.hex}.bin"
    assert path.read_bytes() == b"private policy"
    assert path.stat().st_mode & 0o777 == 0o600
    stored = storage.get(tenant_id, document_id)
    metadata = storage.metadata(tenant_id, document_id)
    assert stored.content == b"private policy"
    assert stored.content_type == "text/plain; charset=utf-8"
    assert metadata.size == len(b"private policy")
    assert metadata.etag == stored.etag
    with pytest.raises(FileNotFoundError):
        storage.get(uuid4(), document_id)
    storage.delete(tenant_id, document_id)
    assert not path.exists()


def test_knowledge_ingestion_persists_tenant_scoped_content(
    db_session,
    monkeypatch,
    tmp_path,
):
    tenant_id, _ = create_tenant_user(db_session)
    monkeypatch.setattr(
        knowledge_service,
        "embed_texts",
        lambda texts: [[1.0] + [0.0] * 383 for _ in texts],
    )
    monkeypatch.setattr(
        "backend.app.knowledge.service.get_settings",
        lambda: SimpleNamespace(
            embedding_model_name="test-embedding-model",
        ),
    )
    document = ingest_document(
        db_session,
        tenant_id,
        "Purchase policy",
        "v1",
        "policy.txt",
        b"Purchases over the limit require review.",
        LocalKnowledgeStorage(str(tmp_path)),
    )
    chunk = db_session.scalar(
        select(KnowledgeChunk).where(
            KnowledgeChunk.tenant_id == tenant_id,
            KnowledgeChunk.document_id == document.id,
        )
    )
    assert document.status == "indexed"
    assert chunk.content == "Purchases over the limit require review."
    assert len(chunk.embedding) == 384
    assert (tmp_path / str(tenant_id) / f"{document.id.hex}.bin").exists()


def test_knowledge_document_download_is_admin_only_and_tenant_scoped(
    db_session,
    monkeypatch,
):
    from backend.app.api.routes import knowledge as knowledge_route

    tenant_id, user_id = create_tenant_user(db_session)
    foreign_tenant_id, _ = create_tenant_user(db_session)
    admin_role = Role(name="admin")
    employee_role = Role(name="employee")
    db_session.add_all([admin_role, employee_role])
    db_session.flush()
    role_assignment = UserRole(
        tenant_id=tenant_id,
        user_id=user_id,
        role_id=admin_role.id,
    )
    db_session.add(role_assignment)
    own_document = KnowledgeDocument(
        tenant_id=tenant_id,
        title="Synthetic policy",
        version="v1",
        status="indexed",
        storage_key="opaque-key",
        embedding_model="test-model",
    )
    foreign_document = KnowledgeDocument(
        tenant_id=foreign_tenant_id,
        title="Private foreign policy",
        version="v1",
        status="indexed",
        storage_key="opaque-key",
        embedding_model="test-model",
    )
    db_session.add_all([own_document, foreign_document])
    db_session.commit()

    class FakeStorage:
        calls = []

        def get(self, scoped_tenant_id, document_id):
            self.calls.append((scoped_tenant_id, document_id))
            return KnowledgeObject(b"synthetic policy", "text/plain; charset=utf-8", 16, "etag")

    storage = FakeStorage()
    monkeypatch.setattr(knowledge_route, "_storage", lambda: storage)

    def override_db():
        yield db_session

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_tenant_id] = lambda: tenant_id
    app.dependency_overrides[get_current_user] = lambda: db_session.get(User, user_id)
    try:
        with TestClient(app) as client:
            own_response = client.get(f"/api/v1/knowledge/documents/{own_document.id}/content")
            foreign_response = client.get(f"/api/v1/knowledge/documents/{foreign_document.id}/content")
            assert own_response.status_code == 200
            assert own_response.content == b"synthetic policy"
            assert own_response.headers["x-content-type-options"] == "nosniff"
            assert own_response.headers["cache-control"] == "private, no-store"
            assert f"knowledge-{own_document.id.hex}.txt" in own_response.headers["content-disposition"]
            assert foreign_response.status_code == 404
            assert storage.calls == [(tenant_id, own_document.id)]

            db_session.delete(role_assignment)
            db_session.flush()
            db_session.add(UserRole(
                tenant_id=tenant_id,
                user_id=user_id,
                role_id=employee_role.id,
            ))
            db_session.flush()
            unauthorized_response = client.get(
                f"/api/v1/knowledge/documents/{own_document.id}/content"
            )
            assert unauthorized_response.status_code == 403
    finally:
        app.dependency_overrides.clear()


def test_training_examples_reject_unknown_fields_and_boolean_features():
    with pytest.raises(ValueError):
        TrainingExample(features={"password": "no"}, label="low")
    with pytest.raises(ValueError):
        TrainingExample(features={"amount": True}, label="low")


def test_s3_knowledge_storage_uses_opaque_tenant_scoped_keys():
    class FakeS3Client:
        def __init__(self):
            self.calls = []

        def put_object(self, **kwargs):
            self.calls.append(("put", kwargs))

        def delete_object(self, **kwargs):
            self.calls.append(("delete", kwargs))

    client = FakeS3Client()
    storage = S3KnowledgeStorage(
        "private-documents",
        prefix="platform",
        client=client,
    )
    tenant_a = uuid4()
    tenant_b = uuid4()
    document_id = uuid4()

    storage.put(tenant_a, document_id, b"synthetic policy")
    storage.delete(tenant_a, document_id)
    storage.put(tenant_b, document_id, b"synthetic policy")

    put_key_a = client.calls[0][1]["Key"]
    delete_key_a = client.calls[1][1]["Key"]
    put_key_b = client.calls[2][1]["Key"]
    assert put_key_a == delete_key_a
    assert put_key_a.startswith(f"platform/tenants/{tenant_a.hex}/knowledge/")
    assert put_key_a.endswith(f"/{document_id.hex}.bin")
    assert put_key_b.startswith(f"platform/tenants/{tenant_b.hex}/knowledge/")
    assert put_key_a != put_key_b
    assert "ACL" not in client.calls[0][1]
    assert client.calls[0][1]["Body"] == b"synthetic policy"


def test_s3_knowledge_storage_sanitizes_sdk_errors():
    class BrokenS3Client:
        def put_object(self, **kwargs):
            raise RuntimeError("private sdk detail")

    storage = S3KnowledgeStorage("private-documents", client=BrokenS3Client())
    with pytest.raises(KnowledgeStorageUnavailable, match="write failed") as error:
        storage.put(uuid4(), uuid4(), b"synthetic policy")
    assert "private sdk detail" not in str(error.value)


def test_s3_knowledge_storage_reads_and_returns_metadata():
    class Body:
        closed = False

        def read(self):
            return b"synthetic policy"

        def close(self):
            self.closed = True

    class FakeS3Client:
        def __init__(self):
            self.body = Body()
            self.keys = []

        def get_object(self, **kwargs):
            self.keys.append(kwargs["Key"])
            return {"Body": self.body, "ContentType": "text/plain; charset=utf-8", "ContentLength": 16, "ETag": '"e1"'}

        def head_object(self, **kwargs):
            self.keys.append(kwargs["Key"])
            return {"ContentType": "text/plain; charset=utf-8", "ContentLength": 16, "ETag": '"e1"'}

    tenant_id, document_id = uuid4(), uuid4()
    client = FakeS3Client()
    storage = S3KnowledgeStorage("private-documents", prefix="platform", client=client)
    stored = storage.get(tenant_id, document_id)
    metadata = storage.metadata(tenant_id, document_id)
    expected_key = f"platform/tenants/{tenant_id.hex}/knowledge/{document_id.hex}.bin"
    assert stored.content == b"synthetic policy"
    assert stored.etag == '"e1"'
    assert client.body.closed
    assert metadata.size == 16
    assert client.keys == [expected_key, expected_key]


def test_s3_model_artifact_storage_is_tenant_scoped_and_round_trips():
    class MissingObject(Exception):
        response = {"Error": {"Code": "404"}, "ResponseMetadata": {"HTTPStatusCode": 404}}

    class FakeS3Client:
        def __init__(self):
            self.objects = {}
            self.calls = []

        def put_object(self, **kwargs):
            self.calls.append(("put", kwargs))
            self.objects[kwargs["Key"]] = kwargs["Body"]

        def get_object(self, **kwargs):
            self.calls.append(("get", kwargs))
            return {"Body": BytesIO(self.objects[kwargs["Key"]])}

        def head_object(self, **kwargs):
            self.calls.append(("head", kwargs))
            if kwargs["Key"] not in self.objects:
                raise MissingObject("not found")
            return {}

        def delete_object(self, **kwargs):
            self.calls.append(("delete", kwargs))
            self.objects.pop(kwargs["Key"], None)

    client = FakeS3Client()
    storage = S3ModelArtifactStorage("private-artifacts", prefix="platform", client=client)
    tenant_a, tenant_b, model_id = uuid4(), uuid4(), uuid4()
    storage.put(tenant_a, model_id, b"trusted synthetic model bytes")
    assert storage.exists(tenant_a, model_id)
    assert storage.get(tenant_a, model_id) == b"trusted synthetic model bytes"
    assert not storage.exists(tenant_b, model_id)
    storage.put(tenant_b, model_id, b"tenant B bytes")
    keys = [call[1]["Key"] for call in client.calls if call[0] == "put"]
    assert keys == [
        f"platform/tenants/{tenant_a.hex}/models/{model_id.hex}.joblib",
        f"platform/tenants/{tenant_b.hex}/models/{model_id.hex}.joblib",
    ]
    assert keys[0] != keys[1]
    assert client.calls[0][1]["ContentType"] == "application/x-joblib"
    storage.delete(tenant_a, model_id)
    assert not storage.exists(tenant_a, model_id)


def test_s3_model_artifact_storage_sanitizes_access_failures():
    class BrokenS3Client:
        def get_object(self, **kwargs):
            raise RuntimeError("bucket arn and credentials detail")

    storage = S3ModelArtifactStorage("private-artifacts", prefix="platform", client=BrokenS3Client())
    with pytest.raises(ArtifactStorageError, match="read failed") as error:
        storage.get(uuid4(), uuid4())
    assert "credentials" not in str(error.value)


def test_purchase_intake_uses_the_canonical_type_and_rejects_tenant_input():
    request = PurchaseRequestCreate(
        request_type="purchase",
        payload={
            "title": "  Laptop ",
            "description": " Replacement laptop ",
            "amount": 1200,
            "currency": "usd",
        },
    )
    assert request.request_type == "purchase_request"
    assert request.payload["title"] == "Laptop"
    assert request.payload["currency"] == "USD"
    with pytest.raises(ValidationError):
        PurchaseRequestCreate(
            request_type="purchase",
            payload={
                "title": "Laptop",
                "description": "Replacement",
                "amount": True,
            },
            tenant_id=str(uuid4()),
        )


def training_examples():
    return [
        {
            "features": {
                "amount": amount,
                "category": "computer",
                "vendor": f"vendor-{index % 2}",
            },
            "label": "low" if amount < 500 else "elevated",
        }
        for index, amount in enumerate(
            [100, 150, 200, 250, 300, 350, 400, 450, 1200, 1300, 1400, 1500, 1600, 1700, 1800, 1900]
        )
    ]


def approve_candidate(db, tenant_id, model_id, actor_id):
    db.add(ModelPromotionApproval(
        tenant_id=tenant_id,
        model_id=model_id,
        requested_by=actor_id,
        resolved_by=actor_id,
        status="approved",
        evaluation_json={"meets_minimum": True},
    ))
    db.commit()


def test_model_training_requires_explicit_activation_and_persists_prediction(
    db_session,
    monkeypatch,
    tmp_path,
):
    tenant_id, user_id = create_tenant_user(db_session)
    monkeypatch.setattr(
        ml_service,
        "_artifact_path",
        lambda owner_id, model_id: (
            tmp_path / str(owner_id) / f"{model_id.hex}.joblib"
        ),
    )
    candidate = train_purchase_model(db_session, tenant_id, training_examples())
    assert candidate.status == "candidate"
    assert candidate.metrics_json["holdout_samples"] == 4
    assert db_session.get(MLModel, candidate.id).status == "candidate"

    approve_candidate(db_session, tenant_id, candidate.id, user_id)
    active = activate_purchase_model(db_session, tenant_id, candidate.id)
    assert active.status == "active"

    request = BusinessRequest(
        tenant_id=tenant_id,
        submitted_by=user_id,
        request_type="purchase_request",
        status="submitted",
        payload={
            "title": "Laptop",
            "description": "Replacement laptop",
            "amount": 1800,
            "category": "computer",
        },
    )
    db_session.add(request)
    db_session.commit()
    _, prediction, used_model = predict_purchase_request(
        db_session,
        tenant_id,
        request.id,
    )
    assert used_model.id == active.id
    assert prediction.prediction in {"low", "elevated"}
    assert db_session.scalar(
        select(MLPrediction).where(MLPrediction.id == prediction.id)
    )


def test_missing_model_artifact_cannot_be_activated(
    db_session,
    monkeypatch,
    tmp_path,
):
    tenant_id, _ = create_tenant_user(db_session)
    monkeypatch.setattr(
        ml_service,
        "_artifact_path",
        lambda owner_id, model_id: (
            tmp_path / str(owner_id) / f"{model_id.hex}.joblib"
        ),
    )
    candidate = train_purchase_model(db_session, tenant_id, training_examples())
    approve_candidate(db_session, tenant_id, candidate.id, _)
    ml_service._artifact_path(tenant_id, candidate.id).unlink()
    with pytest.raises(ModelArtifactUnavailable):
        activate_purchase_model(db_session, tenant_id, candidate.id)


def test_model_artifact_checksum_is_rechecked_before_inference(
    db_session,
    monkeypatch,
    tmp_path,
):
    tenant_id, user_id = create_tenant_user(db_session)
    monkeypatch.setattr(
        ml_service,
        "_artifact_path",
        lambda owner_id, model_id: tmp_path / str(owner_id) / f"{model_id.hex}.joblib",
    )
    candidate = train_purchase_model(db_session, tenant_id, training_examples())
    approve_candidate(db_session, tenant_id, candidate.id, user_id)
    activate_purchase_model(db_session, tenant_id, candidate.id)
    request = BusinessRequest(
        tenant_id=tenant_id,
        submitted_by=user_id,
        request_type="purchase_request",
        status="submitted",
        payload={"title": "Laptop", "description": "Synthetic", "amount": 1800, "category": "computer"},
    )
    db_session.add(request)
    db_session.commit()
    ml_service._artifact_path(tenant_id, candidate.id).write_bytes(b"modified after approval")
    with pytest.raises(ModelArtifactUnavailable, match="checksum"):
        predict_purchase_request(db_session, tenant_id, request.id)
    assert db_session.scalar(select(MLPrediction.id)) is None


def test_model_artifact_cannot_emit_an_approval_label(
    db_session,
    monkeypatch,
    tmp_path,
):
    tenant_id, user_id = create_tenant_user(db_session)
    monkeypatch.setattr(
        ml_service,
        "_artifact_path",
        lambda owner_id, model_id: (
            tmp_path / str(owner_id) / f"{model_id.hex}.joblib"
        ),
    )
    candidate = train_purchase_model(db_session, tenant_id, training_examples())
    approve_candidate(db_session, tenant_id, candidate.id, user_id)
    active = activate_purchase_model(db_session, tenant_id, candidate.id)
    request = BusinessRequest(
        tenant_id=tenant_id,
        submitted_by=user_id,
        request_type="purchase_request",
        status="submitted",
        payload={
            "title": "Laptop",
            "description": "Replacement laptop",
            "amount": 1800,
            "category": "computer",
        },
    )
    db_session.add(request)
    db_session.commit()

    class InvalidPipeline:
        classes_ = ["approved"]

        def predict_proba(self, features):
            return np.array([[1.0]])

    monkeypatch.setattr(ml_service.joblib, "load", lambda artifact: InvalidPipeline())
    with pytest.raises(ModelArtifactUnavailable, match="invalid prediction"):
        predict_purchase_request(db_session, tenant_id, request.id)
    assert db_session.scalar(select(MLPrediction.id)) is None
    assert db_session.get(MLModel, active.id).status == "active"
    assert db_session.get(BusinessRequest, request.id).status == "submitted"


class FakeProvider:
    name = "test-provider"
    model_name = "test-model"

    def __init__(self, response):
        self.response = response

    def analyze(self, request_data):
        self.request_data = request_data
        return self.response


def test_ollama_provider_uses_local_json_endpoint_and_blocks_public_hosts():
    def handler(request):
        assert request.url.path == "/api/chat"
        body = httpx.Response(
            200,
            json={"message": {"content": '{"result":"ok"}'}},
        )
        return body

    provider = OllamaProvider(
        "http://host.docker.internal:11434",
        "qwen2.5:3b",
        transport=httpx.MockTransport(handler),
    )
    assert provider.analyze({"field": "value"}) == '{"result":"ok"}'
    with pytest.raises(ValueError):
        OllamaProvider("https://example.com", "model")
    with pytest.raises(ValueError):
        OllamaProvider("http://169.254.169.254", "model")


def test_ollama_provider_timeout_is_surfaced():
    def handler(request):
        raise httpx.ReadTimeout("timeout")

    provider = OllamaProvider(
        "http://host.docker.internal:11434",
        "qwen2.5:3b",
        timeout_seconds=1,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(LLMProviderError):
        provider.analyze({"field": "value"})


def test_bedrock_provider_uses_converse_without_granting_decision_authority():
    class RuntimeClient:
        def __init__(self):
            self.calls = []

        def converse(self, **kwargs):
            self.calls.append(kwargs)
            return {"output": {"message": {"content": [{"text": '{"summary":"advisory","requires_human_review":true}'}]}}}

    class ControlClient:
        def get_foundation_model(self, **kwargs):
            assert kwargs == {"modelIdentifier": "example-model-id"}
            return {"modelDetails": {"modelLifecycle": {"status": "ACTIVE"}}}

    runtime = RuntimeClient()
    provider = BedrockProvider(
        "example-model-id",
        region="us-east-1",
        client=runtime,
        control_client=ControlClient(),
    )
    assert provider.check_status() == {"available": True, "model_available": True, "reason": None}
    result = provider.analyze({"synthetic": "purchase request"})
    assert '"requires_human_review":true' in result
    call = runtime.calls[0]
    assert call["modelId"] == "example-model-id"
    assert call["inferenceConfig"]["temperature"] == 0
    assert "Never approve, reject, or authorize" in call["system"][0]["text"]


def test_bedrock_provider_status_supports_inference_profiles():
    class ControlClient:
        def get_foundation_model(self, **kwargs):
            raise ValueError("not a foundation-model identifier")

        def get_inference_profile(self, **kwargs):
            assert kwargs == {"inferenceProfileIdentifier": "us.example.profile"}
            return {"status": "ACTIVE", "models": [{"modelArn": "arn:example"}]}

    provider = BedrockProvider(
        "us.example.profile",
        region="us-east-1",
        client=object(),
        control_client=ControlClient(),
    )
    assert provider.check_status() == {
        "available": True,
        "model_available": True,
        "reason": None,
    }


def test_bedrock_provider_sanitizes_runtime_failures():
    class BrokenClient:
        def converse(self, **kwargs):
            raise RuntimeError("secret model ARN and request data")

    provider = BedrockProvider("example-model-id", client=BrokenClient())
    with pytest.raises(LLMProviderError, match="analysis request failed") as error:
        provider.analyze({"secret": "synthetic-only"})
    assert "secret model ARN" not in str(error.value)


@pytest.mark.parametrize(
    ("models", "expected"),
    [
        ([{"name": "qwen2.5:3b"}], {"available": True, "model_available": True, "reason": None}),
        ([{"name": "other:latest"}], {"available": True, "model_available": False, "reason": "configured_model_not_present"}),
    ],
)
def test_ollama_status_checks_configured_model(models, expected):
    provider = OllamaProvider(
        "http://host.docker.internal:11434",
        "qwen2.5:3b",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"models": models})
        ),
    )
    assert provider.check_status() == expected


def test_ollama_status_sanitizes_unavailable_provider_error():
    def fail(request):
        raise httpx.ConnectError("private host and port should not escape")

    provider = OllamaProvider(
        "http://host.docker.internal:11434",
        "qwen2.5:3b",
        transport=httpx.MockTransport(fail),
    )
    assert provider.check_status() == {
        "available": False,
        "model_available": False,
        "reason": "local_provider_unreachable",
    }


def test_synthetic_initial_model_candidate_keeps_independent_review_gate(
    db_session, monkeypatch, tmp_path
):
    tenant_id, trainer_id = create_tenant_user(db_session)
    reviewer_id = uuid4()
    db_session.add(User(
        id=reviewer_id,
        tenant_id=tenant_id,
        email=f"{reviewer_id}@example.test",
        password_hash="test-only",
        status="active",
    ))
    db_session.commit()
    settings = SimpleNamespace(model_artifact_root=str(tmp_path))
    monkeypatch.setattr("backend.app.ml.service.get_settings", lambda: settings)
    monkeypatch.setattr("backend.app.ml.improvement.get_settings", lambda: settings)
    examples = [
        {
            "features": {
                "amount": 200 + index * 50,
                "budget_remaining": 8000,
                "category": "synthetic_office",
                "currency": "USD",
            },
            "label": "low",
        }
        for index in range(20)
    ] + [
        {
            "features": {
                "amount": 10000 + index * 500,
                "budget_remaining": 1000,
                "category": "synthetic_restricted",
                "currency": "USD",
            },
            "label": "elevated",
        }
        for index in range(20)
    ]
    dataset, model, promotion, job = create_synthetic_bootstrap_candidate(
        db_session, tenant_id, trainer_id, examples
    )
    assert dataset.snapshot_json["source"] == "synthetic_demo"
    assert dataset.snapshot_hash == model.training_data_hash
    assert model.metadata_json["real_world_performance_claim"] is False
    assert job.status == "completed"
    assert model.status == "candidate"
    assert promotion.status in {"pending", "rejected"}
    with pytest.raises(ImprovementConflict, match="cannot approve their own"):
        resolve_model_promotion(db_session, tenant_id, trainer_id, model.id, "approved")


def test_analysis_status_endpoint_reports_provider_without_endpoint_details(monkeypatch):
    from backend.app.api.routes.analysis import provider_status

    provider = SimpleNamespace(
        name="ollama",
        model_name="qwen2.5:3b",
        check_status=lambda: {
            "available": False,
            "model_available": False,
            "reason": "local_provider_unreachable",
        },
    )
    monkeypatch.setattr(
        "backend.app.api.routes.analysis.create_provider", lambda: provider
    )
    result = provider_status(SimpleNamespace())
    assert result == {
        "provider": "ollama",
        "model": "qwen2.5:3b",
        "available": False,
        "model_available": False,
        "reason": "local_provider_unreachable",
    }
    assert "host.docker.internal" not in str(result)


def test_synthetic_initial_model_bootstrap_is_rejected_outside_development(
    db_session, monkeypatch
):
    from fastapi import HTTPException
    from backend.app.api.routes.ml import bootstrap_initial_model

    tenant_id, user_id = create_tenant_user(db_session)
    monkeypatch.setattr(
        "backend.app.api.routes.ml.get_settings",
        lambda: SimpleNamespace(environment="production"),
    )
    with pytest.raises(HTTPException) as error:
        bootstrap_initial_model(
            SimpleNamespace(examples=[]),
            SimpleNamespace(id=user_id),
            tenant_id,
            db_session,
        )
    assert error.value.status_code == 403


def test_analysis_persists_only_verified_evidence(
    db_session,
    monkeypatch,
):
    tenant_id, user_id = create_tenant_user(db_session)
    request = BusinessRequest(
        tenant_id=tenant_id,
        submitted_by=user_id,
        request_type="purchase_request",
        status="submitted",
        payload={
            "title": "Laptop",
            "description": "Purchase a replacement laptop",
            "amount": 1200,
        },
    )
    document = KnowledgeDocument(
        tenant_id=tenant_id,
        title="Purchase policy",
        version="v1",
        status="indexed",
    )
    db_session.add_all([request, document])
    db_session.flush()
    chunk = KnowledgeChunk(
        tenant_id=tenant_id,
        document_id=document.id,
        chunk_reference="policy:0",
        chunk_index=0,
        content="Purchases over 1000 require human review.",
        embedding=[1.0] + [0.0] * 383,
    )
    db_session.add(chunk)
    db_session.commit()

    monkeypatch.setattr(
        "backend.app.llm.service.predict_purchase_request",
        lambda db, owner, request_id: (
            request,
            SimpleNamespace(
                id=uuid4(),
                prediction="elevated",
                confidence=0.8,
            ),
            SimpleNamespace(
                id=uuid4(),
                task_type="purchase_risk",
                version="v1-test",
            ),
        ),
    )
    monkeypatch.setattr(
        "backend.app.llm.service.retrieve_chunks",
        lambda db, owner, query, limit: [
            {
                "chunk_id": chunk.id,
                "document_id": document.id,
                "title": document.title,
                "version": document.version,
                "chunk_index": chunk.chunk_index,
                "content": chunk.content,
                "similarity": 0.9,
            }
        ],
    )
    record = analyze_purchase_request(
        db_session,
        tenant_id,
        request.id,
        FakeProvider(
            {
                "summary": "Review is required by the cited policy.",
                "risk_level": "medium",
                "policy_alignment": "aligned",
                "requires_human_review": True,
                "evidence": [
                    {
                        "chunk_id": str(chunk.id),
                        "quote": "Purchases over 1000 require human review.",
                    }
                ],
            }
        ),
    )
    assert record.result_json["decision_authority"] == "advisory_only"
    assert record.result_json["evidence"][0]["document_id"] == str(document.id)
    assert record.result_json["ml_signal"]["model_version"] == "v1-test"

    with pytest.raises(AnalysisUnavailable):
        analyze_purchase_request(
            db_session,
            tenant_id,
            request.id,
            FakeProvider(
                {
                    "summary": "Unsupported claim.",
                    "risk_level": "low",
                    "policy_alignment": "unclear",
                    "requires_human_review": False,
                    "evidence": [
                        {
                            "chunk_id": str(chunk.id),
                            "quote": "This quote is not in the source.",
                        }
                    ],
                }
            ),
        )
    assert len(db_session.scalars(select(LLMAnalysis)).all()) == 1


@pytest.mark.parametrize(
    "failure",
    ["provider", "retrieval", "missing_evidence", "invalid_output"],
)
def test_analysis_failures_do_not_persist_analysis(
    failure,
    db_session,
    monkeypatch,
):
    tenant_id, user_id = create_tenant_user(db_session)
    request = BusinessRequest(
        tenant_id=tenant_id,
        submitted_by=user_id,
        request_type="purchase_request",
        status="submitted",
        payload={
            "title": "Laptop",
            "description": "Replacement laptop",
            "amount": 1200,
        },
    )
    db_session.add(request)
    db_session.commit()
    monkeypatch.setattr(
        "backend.app.llm.service.predict_purchase_request",
        lambda db, owner, request_id: (
            request,
            SimpleNamespace(
                id=uuid4(),
                prediction="elevated",
                confidence=0.8,
            ),
            SimpleNamespace(
                id=uuid4(),
                task_type="purchase_risk",
                version="v1-test",
            ),
        ),
    )
    chunks = [
        {
            "chunk_id": uuid4(),
            "document_id": uuid4(),
            "title": "Purchase policy",
            "version": "v1",
            "chunk_index": 0,
            "content": "Purchases require review.",
            "similarity": 0.9,
        }
    ]

    def fail_retrieval(*args, **kwargs):
        raise KnowledgeSearchUnavailable

    if failure == "retrieval":
        monkeypatch.setattr(
            "backend.app.llm.service.retrieve_chunks",
            fail_retrieval,
        )
    else:
        monkeypatch.setattr(
            "backend.app.llm.service.retrieve_chunks",
            lambda *args, **kwargs: (
                [] if failure == "missing_evidence" else chunks
            ),
        )

    class FailingProvider(FakeProvider):
        def analyze(self, request_data):
            raise LLMProviderError("provider unavailable")

    if failure == "provider":
        provider = FailingProvider(None)
    elif failure == "invalid_output":
        provider = FakeProvider(
            {
                "summary": "Human review is required.",
                "risk_level": "medium",
                "policy_alignment": "aligned",
                "requires_human_review": True,
                "evidence": [
                    {
                        "chunk_id": str(chunks[0]["chunk_id"]),
                        "quote": "Purchases require review.",
                        "approved": True,
                    }
                ],
            }
        )
    else:
        provider = FakeProvider(
            {
                "summary": "Human review is required.",
                "risk_level": "medium",
                "policy_alignment": "aligned",
                "requires_human_review": True,
                "evidence": [
                    {
                        "chunk_id": str(chunks[0]["chunk_id"]),
                        "quote": "Purchases require review.",
                    }
                ],
            }
        )
    with pytest.raises(AnalysisUnavailable):
        analyze_purchase_request(db_session, tenant_id, request.id, provider)
    assert db_session.scalar(select(LLMAnalysis.id)) is None
    assert db_session.get(BusinessRequest, request.id).status == "submitted"


@pytest.mark.parametrize(
    ("prediction_label", "confidence"),
    [
        ("approved", 1.0),
        ("low", float("nan")),
        ("elevated", 1.01),
        ("low", True),
        ("elevated", None),
    ],
)
def test_analysis_rejects_invalid_prediction_before_retrieval_or_provider(
    prediction_label,
    confidence,
    db_session,
    monkeypatch,
):
    tenant_id, user_id = create_tenant_user(db_session)
    request = BusinessRequest(
        tenant_id=tenant_id,
        submitted_by=user_id,
        request_type="purchase_request",
        status="submitted",
        payload={
            "title": "Laptop",
            "description": "Replacement laptop",
            "amount": 1200,
        },
    )
    db_session.add(request)
    db_session.commit()
    monkeypatch.setattr(
        "backend.app.llm.service.predict_purchase_request",
        lambda db, owner, request_id: (
            request,
            SimpleNamespace(
                id=uuid4(),
                prediction=prediction_label,
                confidence=confidence,
            ),
            SimpleNamespace(
                id=uuid4(),
                task_type="purchase_risk",
                version="v1-test",
            ),
        ),
    )
    monkeypatch.setattr(
        "backend.app.llm.service.retrieve_chunks",
        lambda *args, **kwargs: pytest.fail(
            "retrieval must not run for invalid prediction"
        ),
    )
    with pytest.raises(AnalysisUnavailable, match="ML prediction is invalid"):
        analyze_purchase_request(
            db_session,
            tenant_id,
            request.id,
            FakeProvider(None),
        )
    assert db_session.scalar(select(LLMAnalysis.id)) is None
    assert db_session.get(BusinessRequest, request.id).status == "submitted"


def test_provider_configuration_failure_returns_unavailable_without_analysis(
    db_session,
    monkeypatch,
):
    tenant_id, user_id = create_tenant_user(db_session)
    request = BusinessRequest(
        tenant_id=tenant_id,
        submitted_by=user_id,
        request_type="purchase_request",
        status="submitted",
        payload={
            "title": "Laptop",
            "description": "Replacement laptop",
            "amount": 1200,
        },
    )
    db_session.add(request)
    db_session.commit()

    def override_db():
        yield db_session

    def invalid_provider():
        raise LLMProviderError("invalid endpoint")

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_tenant_id] = lambda: tenant_id
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=user_id, tenant_id=tenant_id
    )
    monkeypatch.setattr(
        "backend.app.api.routes.analysis.create_provider",
        invalid_provider,
    )
    try:
        with TestClient(app) as client:
            response = client.post(
                f"/api/v1/analysis/purchase/{request.id}"
            )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 503
    assert db_session.scalar(select(LLMAnalysis.id)) is None
