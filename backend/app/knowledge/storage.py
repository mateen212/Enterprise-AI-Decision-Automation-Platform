from dataclasses import dataclass
import hashlib
from pathlib import Path
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True)
class KnowledgeObject:
    content: bytes
    content_type: str
    size: int
    etag: str | None = None


@dataclass(frozen=True)
class KnowledgeObjectMetadata:
    content_type: str
    size: int
    etag: str | None = None


class KnowledgeStorage(Protocol):
    def put(
        self,
        tenant_id: UUID,
        document_id: UUID,
        content: bytes,
        content_type: str | None = None,
    ) -> None: ...

    def get(self, tenant_id: UUID, document_id: UUID) -> KnowledgeObject: ...

    def metadata(
        self,
        tenant_id: UUID,
        document_id: UUID,
    ) -> KnowledgeObjectMetadata: ...

    def delete(self, tenant_id: UUID, document_id: UUID) -> None: ...


class KnowledgeStorageUnavailable(OSError):
    pass


class KnowledgeObjectNotFound(FileNotFoundError):
    pass


def _content_type(content: bytes) -> str:
    if content.startswith(b"%PDF-"):
        return "application/pdf"
    return "text/plain; charset=utf-8"


class LocalKnowledgeStorage:
    def __init__(self, root: str):
        self.root = Path(root).resolve()

    def _path(self, tenant_id: UUID, document_id: UUID) -> Path:
        path = (self.root / str(tenant_id) / f"{document_id.hex}.bin").resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("Knowledge storage path escaped its configured root")
        return path

    def put(
        self,
        tenant_id: UUID,
        document_id: UUID,
        content: bytes,
        content_type: str | None = None,
    ) -> None:
        path = self._path(tenant_id, document_id)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with path.open("xb") as file:
            file.write(content)
        path.chmod(0o600)

    def get(self, tenant_id: UUID, document_id: UUID) -> KnowledgeObject:
        path = self._path(tenant_id, document_id)
        try:
            content = path.read_bytes()
        except FileNotFoundError as error:
            raise KnowledgeObjectNotFound("Knowledge object not found") from error
        except OSError as error:
            raise KnowledgeStorageUnavailable("Knowledge object read failed") from error
        return KnowledgeObject(
            content=content,
            content_type=_content_type(content),
            size=len(content),
            etag=hashlib.sha256(content).hexdigest(),
        )

    def metadata(
        self,
        tenant_id: UUID,
        document_id: UUID,
    ) -> KnowledgeObjectMetadata:
        path = self._path(tenant_id, document_id)
        try:
            content = path.read_bytes()
            return KnowledgeObjectMetadata(
                content_type=_content_type(content),
                size=len(content),
                etag=hashlib.sha256(content).hexdigest(),
            )
        except FileNotFoundError as error:
            raise KnowledgeObjectNotFound("Knowledge object not found") from error
        except OSError as error:
            raise KnowledgeStorageUnavailable("Knowledge object metadata is unavailable") from error

    def delete(self, tenant_id: UUID, document_id: UUID) -> None:
        try:
            self._path(tenant_id, document_id).unlink(missing_ok=True)
        except OSError as error:
            raise KnowledgeStorageUnavailable("Knowledge object cleanup failed") from error


class S3KnowledgeStorage:
    """Tenant-prefixed document storage using the AWS SDK credential chain."""

    def __init__(
        self,
        bucket: str,
        *,
        prefix: str = "enterprise-ai",
        region: str | None = None,
        client=None,
    ):
        if not bucket or not bucket.strip():
            raise ValueError("An S3 bucket is required")
        self.bucket = bucket.strip()
        self.prefix = prefix.strip("/")
        if client is None:
            try:
                import boto3
            except ImportError as error:
                raise KnowledgeStorageUnavailable(
                    "AWS document storage requires the boto3 SDK"
                ) from error
            client = boto3.client("s3", region_name=region)
        self.client = client

    def _key(self, tenant_id: UUID, document_id: UUID) -> str:
        key = f"tenants/{tenant_id.hex}/knowledge/{document_id.hex}.bin"
        return f"{self.prefix}/{key}" if self.prefix else key

    @staticmethod
    def _not_found(error: Exception) -> bool:
        response = getattr(error, "response", None)
        if not isinstance(response, dict):
            return False
        details = response.get("Error", {})
        metadata = response.get("ResponseMetadata", {})
        return (
            details.get("Code") in {"404", "NoSuchKey", "NotFound"}
            or metadata.get("HTTPStatusCode") == 404
        )

    def put(
        self,
        tenant_id: UUID,
        document_id: UUID,
        content: bytes,
        content_type: str | None = None,
    ) -> None:
        try:
            self.client.put_object(
                Bucket=self.bucket,
                Key=self._key(tenant_id, document_id),
                Body=content,
                ContentType=content_type or _content_type(content),
            )
        except Exception as error:
            raise KnowledgeStorageUnavailable(
                "Knowledge object storage write failed"
            ) from error

    def get(self, tenant_id: UUID, document_id: UUID) -> KnowledgeObject:
        body = None
        try:
            response = self.client.get_object(
                Bucket=self.bucket,
                Key=self._key(tenant_id, document_id),
            )
            body = response["Body"]
            content = body.read()
            if not isinstance(content, bytes):
                raise TypeError("S3 response body must be bytes")
            return KnowledgeObject(
                content=content,
                content_type=response.get("ContentType") or _content_type(content),
                size=int(response.get("ContentLength", len(content))),
                etag=response.get("ETag"),
            )
        except Exception as error:
            if self._not_found(error):
                raise KnowledgeObjectNotFound("Knowledge object not found") from error
            raise KnowledgeStorageUnavailable("Knowledge object read failed") from error
        finally:
            close = getattr(body, "close", None)
            if callable(close):
                close()

    def metadata(
        self,
        tenant_id: UUID,
        document_id: UUID,
    ) -> KnowledgeObjectMetadata:
        try:
            response = self.client.head_object(
                Bucket=self.bucket,
                Key=self._key(tenant_id, document_id),
            )
            return KnowledgeObjectMetadata(
                content_type=response.get("ContentType") or "application/octet-stream",
                size=int(response["ContentLength"]),
                etag=response.get("ETag"),
            )
        except Exception as error:
            if self._not_found(error):
                raise KnowledgeObjectNotFound("Knowledge object not found") from error
            raise KnowledgeStorageUnavailable(
                "Knowledge object metadata is unavailable"
            ) from error

    def delete(self, tenant_id: UUID, document_id: UUID) -> None:
        try:
            self.client.delete_object(
                Bucket=self.bucket,
                Key=self._key(tenant_id, document_id),
            )
        except Exception as error:
            raise KnowledgeStorageUnavailable(
                "Knowledge object cleanup failed"
            ) from error


def create_knowledge_storage(settings) -> KnowledgeStorage:
    if settings.knowledge_storage_backend == "local":
        return LocalKnowledgeStorage(settings.knowledge_storage_root)
    if settings.knowledge_storage_backend == "s3":
        return S3KnowledgeStorage(
            settings.knowledge_s3_bucket,
            prefix=settings.knowledge_s3_prefix,
            region=settings.knowledge_s3_region,
        )
    raise ValueError("Unsupported knowledge storage backend")
