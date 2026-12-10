from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from pydantic import ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.db.base import Base
from backend.app.knowledge import service as knowledge_service
from backend.app.knowledge.service import (
    DocumentProcessingError,
    chunk_text,
    ingest_document,
    parse_document,
)
from backend.app.knowledge.storage import LocalKnowledgeStorage
from backend.app.llm.provider import LLMProviderError, OllamaProvider
from backend.app.llm.service import (
    AnalysisUnavailable,
    analyze_purchase_request,
)
from backend.app.api.routes.requests import PurchaseRequestCreate
from backend.app.ml import service as ml_service
from backend.app.ml.schemas import TrainingExample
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
    Tenant,
    User,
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


def test_training_examples_reject_unknown_fields_and_boolean_features():
    with pytest.raises(ValueError):
        TrainingExample(features={"password": "no"}, label="low")
    with pytest.raises(ValueError):
        TrainingExample(features={"amount": True}, label="low")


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
    ml_service._artifact_path(tenant_id, candidate.id).unlink()
    with pytest.raises(ModelArtifactUnavailable):
        activate_purchase_model(db_session, tenant_id, candidate.id)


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
