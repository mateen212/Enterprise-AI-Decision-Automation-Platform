import json
import math
import re
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.llm.provider import (
    AnalysisProvider,
    BedrockProvider,
    LLMProviderError,
    OllamaProvider,
)
from backend.app.ml.service import (
    BusinessRequestNotFound,
    ModelConfigurationError,
    predict_purchase_request,
)
from backend.app.knowledge.service import (
    EmbeddingUnavailable,
    KnowledgeSearchUnavailable,
    retrieve_chunks,
)
from backend.app.models import (
    BusinessRequest,
    LLMAnalysis,
    MLModel,
    MLPrediction,
)


PROMPT_VERSION = "purchase-analysis-v1"


class EvidenceCitation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chunk_id: UUID
    quote: str = Field(min_length=1, max_length=400)


class PurchaseAnalysisResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=1, max_length=1000)
    risk_level: Literal["low", "medium", "high", "unknown"]
    policy_alignment: Literal["aligned", "conflict", "unclear"]
    requires_human_review: bool
    evidence: list[EvidenceCitation] = Field(min_length=1, max_length=5)

    @model_validator(mode="after")
    def require_review_for_high_risk(self):
        if (
            self.risk_level == "high" or self.policy_alignment == "conflict"
        ) and not self.requires_human_review:
            raise ValueError("High-risk or conflicting analysis requires human review")
        return self


class AnalysisUnavailable(RuntimeError):
    pass


def create_provider() -> AnalysisProvider:
    settings = get_settings()
    if getattr(settings, "llm_provider", "ollama") == "bedrock":
        try:
            return BedrockProvider(
                settings.bedrock_model_id,
                getattr(settings, "bedrock_region", None),
            )
        except (ValueError, LLMProviderError) as error:
            raise LLMProviderError("AWS Bedrock configuration is unavailable") from error
    try:
        return OllamaProvider(
            settings.ollama_base_url,
            settings.ollama_model,
            settings.ollama_timeout_seconds,
        )
    except ValueError as error:
        raise LLMProviderError("Local Ollama configuration is invalid") from error


def _normalized(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _validate_citations(
    result: PurchaseAnalysisResult,
    chunks: list[dict],
) -> list[dict]:
    by_id = {str(chunk["chunk_id"]): chunk for chunk in chunks}
    citations = []
    seen = set()
    for evidence in result.evidence:
        key = str(evidence.chunk_id)
        chunk = by_id.get(key)
        quote = _normalized(evidence.quote)
        if chunk is None or key in seen or quote not in _normalized(chunk["content"] or ""):
            raise AnalysisUnavailable(
                "LLM returned an invalid or unsupported evidence citation"
            )
        seen.add(key)
        citations.append(
            {
                "chunk_id": key,
                "document_id": str(chunk["document_id"]),
                "title": chunk["title"],
                "version": chunk["version"],
                "chunk_index": chunk["chunk_index"],
                "quote": evidence.quote,
            }
        )
    return citations


def analyze_purchase_request(
    db: Session,
    tenant_id: UUID,
    request_id: UUID,
    provider: AnalysisProvider | None = None,
    prediction_context: tuple[BusinessRequest, MLPrediction, MLModel] | None = None,
    retrieved_chunks: list[dict] | None = None,
    workflow_run_id: UUID | None = None,
) -> LLMAnalysis:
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
        existing_analysis = db.scalar(
            select(LLMAnalysis).where(
                LLMAnalysis.tenant_id == tenant_id,
                LLMAnalysis.workflow_run_id == workflow_run_id,
            )
        )
        if existing_analysis is not None:
            return existing_analysis

    if prediction_context is None:
        if workflow_run_id is None:
            _, prediction, model = predict_purchase_request(
                db,
                tenant_id,
                request_id,
            )
        else:
            _, prediction, model = predict_purchase_request(
                db,
                tenant_id,
                request_id,
                workflow_run_id=workflow_run_id,
            )
    else:
        context_request, prediction, model = prediction_context
        if (
            context_request.id != request.id
            or context_request.tenant_id != tenant_id
            or prediction.tenant_id != tenant_id
            or prediction.request_id != request.id
            or model.tenant_id != tenant_id
            or model.id != prediction.model_id
        ):
            raise AnalysisUnavailable("Analysis context is invalid")
    if model.task_type != "purchase_risk" or prediction.prediction not in {
        "low",
        "elevated",
    }:
        raise AnalysisUnavailable("ML prediction is invalid")
    try:
        prediction_confidence = float(prediction.confidence)
    except (TypeError, ValueError, OverflowError) as error:
        raise AnalysisUnavailable("ML prediction is invalid") from error
    if (
        isinstance(prediction.confidence, bool)
        or not math.isfinite(prediction_confidence)
        or not 0 <= prediction_confidence <= 1
    ):
        raise AnalysisUnavailable("ML prediction is invalid")

    query = " ".join(
        str(request.payload.get(field, ""))
        for field in ("title", "description", "category", "vendor")
    ).strip()[:2000]
    if not query:
        raise ModelConfigurationError("Purchase request has no searchable description")
    if retrieved_chunks is None:
        try:
            chunks = retrieve_chunks(db, tenant_id, query, limit=5)
        except (EmbeddingUnavailable, KnowledgeSearchUnavailable) as error:
            raise AnalysisUnavailable("Knowledge retrieval is unavailable") from error
    else:
        chunks = retrieved_chunks
    if not chunks:
        raise AnalysisUnavailable("No tenant knowledge is available for analysis")

    request_data = {
        "request": {
            key: str(request.payload[key])[:4000]
            for key in ("title", "description", "amount", "currency", "vendor")
            if key in request.payload
        },
        "ml_signal": {
            "task_type": model.task_type,
            "model_version": model.version,
            "risk_label": prediction.prediction,
            "confidence": prediction.confidence,
        },
        "policy_excerpts": [
            {
                "chunk_id": str(chunk["chunk_id"]),
                "title": chunk["title"],
                "version": chunk["version"],
                "text": chunk["content"],
            }
            for chunk in chunks
        ],
    }
    active_provider = provider or create_provider()
    try:
        provider_result = active_provider.analyze(request_data)
        if isinstance(provider_result, str):
            provider_result = json.loads(provider_result)
        result = PurchaseAnalysisResult.model_validate(provider_result)
    except (
        LLMProviderError,
        json.JSONDecodeError,
        ValidationError,
        TypeError,
    ) as error:
        raise AnalysisUnavailable("LLM provider returned no valid analysis") from error

    citations = _validate_citations(result, chunks)
    record = LLMAnalysis(
        id=uuid4(),
        tenant_id=tenant_id,
        request_id=request.id,
        workflow_run_id=workflow_run_id,
        provider_name=active_provider.name,
        model_name=active_provider.model_name,
        prompt_version=PROMPT_VERSION,
        result_json={
            **result.model_dump(mode="json", exclude={"evidence"}),
            "evidence": citations,
            "ml_signal": {
                "prediction_id": str(prediction.id),
                "model_id": str(model.id),
                "model_version": model.version,
                "risk_label": prediction.prediction,
                "confidence": prediction.confidence,
            },
            "decision_authority": "advisory_only",
        },
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record
