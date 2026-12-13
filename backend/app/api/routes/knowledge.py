from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.db.session import get_db
from backend.app.identity.dependencies import get_current_tenant_id, require_roles
from backend.app.knowledge.service import (
    DocumentProcessingError,
    EmbeddingUnavailable,
    KnowledgeSearchUnavailable,
    ingest_document,
    retrieve_chunks,
)
from backend.app.knowledge.storage import (
    KnowledgeObjectNotFound,
    KnowledgeStorageUnavailable,
    create_knowledge_storage,
)
from backend.app.models import KnowledgeChunk, KnowledgeDocument, User


router = APIRouter(prefix="/api/v1/knowledge", tags=["Knowledge"])


class KnowledgeSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=2000)
    limit: int = Field(default=5, ge=1, le=10)


def _storage():
    return create_knowledge_storage(get_settings())


def _document_response(document: KnowledgeDocument) -> dict:
    return {
        "id": document.id,
        "tenant_id": document.tenant_id,
        "title": document.title,
        "version": document.version,
        "status": document.status,
        "created_at": document.created_at,
    }


@router.post("/documents", status_code=status.HTTP_201_CREATED)
async def upload_document(
    title: str = Form(..., min_length=1, max_length=300),
    version: str = Form(..., min_length=1, max_length=40),
    file: UploadFile = File(...),
    current_user: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    settings = get_settings()
    if not file.filename:
        raise HTTPException(status_code=422, detail="A filename is required")
    content = await file.read(settings.knowledge_max_upload_bytes + 1)
    if len(content) > settings.knowledge_max_upload_bytes:
        raise HTTPException(status_code=413, detail="Document exceeds upload limit")
    try:
        document = ingest_document(
            db,
            tenant_id,
            title,
            version,
            file.filename,
            content,
            _storage(),
        )
    except DocumentProcessingError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except (EmbeddingUnavailable, OSError) as error:
        raise HTTPException(
            status_code=503,
            detail="Document processing is unavailable",
        ) from error
    return _document_response(document)


@router.get("/documents")
def list_documents(
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    documents = db.scalars(
        select(KnowledgeDocument)
        .where(KnowledgeDocument.tenant_id == tenant_id)
        .order_by(KnowledgeDocument.created_at.desc())
    ).all()
    return [_document_response(item) for item in documents]


@router.get("/documents/{document_id}")
def get_document(
    document_id: UUID,
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    document = db.scalar(
        select(KnowledgeDocument).where(
            KnowledgeDocument.tenant_id == tenant_id,
            KnowledgeDocument.id == document_id,
        )
    )
    if document is None:
        raise HTTPException(status_code=404, detail="Knowledge document not found")
    return _document_response(document)


@router.get("/documents/{document_id}/content")
def download_document(
    document_id: UUID,
    current_user: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    document = db.scalar(
        select(KnowledgeDocument).where(
            KnowledgeDocument.tenant_id == tenant_id,
            KnowledgeDocument.id == document_id,
        )
    )
    if document is None or document.status != "indexed":
        raise HTTPException(status_code=404, detail="Knowledge document not found")
    try:
        stored = _storage().get(tenant_id, document.id)
    except KnowledgeObjectNotFound as error:
        raise HTTPException(status_code=404, detail="Knowledge document content not found") from error
    except KnowledgeStorageUnavailable as error:
        raise HTTPException(status_code=503, detail="Knowledge document content is unavailable") from error
    content_type = stored.content_type
    if content_type not in {"application/pdf", "text/plain; charset=utf-8"}:
        raise HTTPException(status_code=415, detail="Stored document type is not supported")
    extension = "pdf" if content_type == "application/pdf" else "txt"
    return Response(
        content=stored.content,
        media_type=content_type,
        headers={
            "Content-Disposition": f'attachment; filename="knowledge-{document.id.hex}.{extension}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.delete("/documents/{document_id}")
def delete_document(
    document_id: UUID,
    current_user: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    document = db.scalar(
        select(KnowledgeDocument).where(
            KnowledgeDocument.tenant_id == tenant_id,
            KnowledgeDocument.id == document_id,
        )
    )
    if document is None:
        raise HTTPException(status_code=404, detail="Knowledge document not found")
    db.execute(
        delete(KnowledgeChunk).where(
            KnowledgeChunk.tenant_id == tenant_id,
            KnowledgeChunk.document_id == document_id,
        )
    )
    db.delete(document)
    db.commit()
    try:
        _storage().delete(tenant_id, document_id)
    except OSError as error:
        raise HTTPException(
            status_code=500,
            detail="Document metadata was deleted but file cleanup failed",
        ) from error
    return {"deleted": True}


@router.post("/search")
def search_knowledge(
    body: KnowledgeSearchRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    try:
        return retrieve_chunks(db, tenant_id, body.query.strip(), body.limit)
    except KnowledgeSearchUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except EmbeddingUnavailable as error:
        raise HTTPException(status_code=503, detail="Embedding service unavailable") from error
