from functools import lru_cache
import hashlib
import io
import re
from uuid import UUID, uuid4

from pypdf import PdfReader
from pypdf.errors import PdfReadError
from sentence_transformers import SentenceTransformer
from huggingface_hub.errors import HfHubHTTPError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.knowledge.storage import KnowledgeStorage
from backend.app.models import KnowledgeChunk, KnowledgeDocument


EMBEDDING_DIMENSIONS = 384
CHUNK_SIZE = 1000
CHUNK_OVERLAP = 150
MAX_PDF_PAGES = 1000
MAX_EXTRACTED_CHARACTERS = 2_000_000


class DocumentProcessingError(ValueError):
    pass


class KnowledgeSearchUnavailable(RuntimeError):
    pass


class EmbeddingUnavailable(RuntimeError):
    pass


@lru_cache(maxsize=1)
def _embedding_model() -> SentenceTransformer:
    settings = get_settings()
    return SentenceTransformer(
        settings.embedding_model_name,
        device="cpu",
        cache_folder=settings.embedding_cache_dir,
        local_files_only=settings.embedding_local_files_only,
    )


def parse_document(filename: str, content: bytes) -> str:
    suffix = filename.rpartition(".")[2].lower()
    if suffix == "txt":
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise DocumentProcessingError(
                "Text files must use UTF-8 encoding"
            ) from error
    elif suffix == "pdf":
        if not content.startswith(b"%PDF-"):
            raise DocumentProcessingError("The uploaded file is not a valid PDF")
        try:
            reader = PdfReader(io.BytesIO(content), strict=True)
            if reader.is_encrypted:
                raise DocumentProcessingError("Encrypted PDF files are not supported")
            if len(reader.pages) > MAX_PDF_PAGES:
                raise DocumentProcessingError("PDF exceeds the page limit")
            page_texts = []
            character_count = 0
            for page in reader.pages:
                page_text = page.extract_text() or ""
                character_count += len(page_text)
                if character_count > MAX_EXTRACTED_CHARACTERS:
                    raise DocumentProcessingError(
                        "Document exceeds the extracted-text limit"
                    )
                page_texts.append(page_text)
            text = "\n".join(page_texts)
        except (PdfReadError, EOFError) as error:
            raise DocumentProcessingError(
                "The uploaded PDF could not be parsed"
            ) from error
    else:
        raise DocumentProcessingError("Only UTF-8 TXT and PDF files are supported")

    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\x00", "").strip()
    if len(text) > MAX_EXTRACTED_CHARACTERS:
        raise DocumentProcessingError("Document exceeds the extracted-text limit")
    if not text:
        raise DocumentProcessingError("The uploaded document contains no text")
    return text


def chunk_text(text: str) -> list[str]:
    normalized = re.sub(r"\s+", " ", text).strip()
    chunks: list[str] = []
    start = 0
    while start < len(normalized):
        end = min(start + CHUNK_SIZE, len(normalized))
        if end < len(normalized):
            boundary = normalized.rfind(" ", start, end)
            if boundary > start + CHUNK_SIZE // 2:
                end = boundary
        chunk = normalized[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(normalized):
            break
        start = max(start + 1, end - CHUNK_OVERLAP)
    return chunks


def embed_texts(texts: list[str]) -> list[list[float]]:
    try:
        vectors = _embedding_model().encode(
            texts,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
    except (HfHubHTTPError, OSError, RuntimeError) as error:
        settings = get_settings()
        if settings.embedding_local_files_only:
            message = (
                f"Embedding model '{settings.embedding_model_name}' is not available "
                "in the local cache while EMBEDDING_LOCAL_FILES_ONLY is enabled"
            )
        else:
            message = "Local embedding model is unavailable"
        raise EmbeddingUnavailable(message) from error
    if vectors.shape != (len(texts), EMBEDDING_DIMENSIONS):
        raise RuntimeError("Embedding model returned an unexpected vector shape")
    return vectors.tolist()


def ingest_document(
    db: Session,
    tenant_id: UUID,
    title: str,
    version: str,
    filename: str,
    content: bytes,
    storage: KnowledgeStorage,
) -> KnowledgeDocument:
    if not title.strip() or not version.strip():
        raise DocumentProcessingError("Document title and version must not be blank")
    text = parse_document(filename, content)
    chunks = chunk_text(text)
    vectors = embed_texts(chunks)
    document_id = uuid4()
    storage.put(tenant_id, document_id, content)
    settings = get_settings()
    document = KnowledgeDocument(
        id=document_id,
        tenant_id=tenant_id,
        title=title.strip(),
        version=version.strip(),
        status="indexed",
        storage_key=document_id.hex,
        embedding_model=settings.embedding_model_name,
    )
    db.add(document)
    try:
        # The chunk rows reference the document through a composite
        # tenant/document foreign key. Persist the parent before its chunks.
        db.flush()
        db.add_all(
            KnowledgeChunk(
                id=uuid4(),
                tenant_id=tenant_id,
                document_id=document_id,
                chunk_reference=f"{document_id.hex}:{index}",
                chunk_index=index,
                content_hash=hashlib.sha256(chunk.encode("utf-8")).hexdigest(),
                content=chunk,
                embedding=vector,
            )
            for index, (chunk, vector) in enumerate(zip(chunks, vectors, strict=True))
        )
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        storage.delete(tenant_id, document_id)
        raise
    db.refresh(document)
    return document


def retrieve_chunks(
    db: Session,
    tenant_id: UUID,
    query: str,
    limit: int = 5,
) -> list[dict]:
    if db.get_bind().dialect.name != "postgresql":
        raise KnowledgeSearchUnavailable(
            "Semantic knowledge search requires PostgreSQL with pgvector"
        )
    query_vector = embed_texts([query])[0]
    distance = KnowledgeChunk.embedding.cosine_distance(query_vector)
    statement = (
        select(KnowledgeChunk, KnowledgeDocument, distance.label("distance"))
        .join(
            KnowledgeDocument,
            (KnowledgeDocument.tenant_id == KnowledgeChunk.tenant_id)
            & (KnowledgeDocument.id == KnowledgeChunk.document_id),
        )
        .where(
            KnowledgeChunk.tenant_id == tenant_id,
            KnowledgeChunk.embedding.is_not(None),
            KnowledgeDocument.status == "indexed",
        )
        .order_by(distance)
        .limit(limit)
    )
    return [
        {
            "chunk_id": chunk.id,
            "document_id": document.id,
            "title": document.title,
            "version": document.version,
            "chunk_index": chunk.chunk_index,
            "content": chunk.content,
            "similarity": 1.0 - float(distance_value),
        }
        for chunk, document, distance_value in db.execute(statement)
    ]
