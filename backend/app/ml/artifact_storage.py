"""Tenant-scoped storage for trained model artifacts.

Artifacts are opaque joblib bytes. Callers must verify the persisted SHA-256
before deserializing them because joblib/pickle is executable serialization.
"""

import hashlib
from pathlib import Path
from typing import Callable, Protocol
from uuid import UUID


class ArtifactStorageError(OSError):
    pass


class ModelArtifactStorage(Protocol):
    def put(self, tenant_id: UUID, model_id: UUID, content: bytes) -> None: ...

    def get(self, tenant_id: UUID, model_id: UUID) -> bytes: ...

    def exists(self, tenant_id: UUID, model_id: UUID) -> bool: ...

    def delete(self, tenant_id: UUID, model_id: UUID) -> None: ...


class LocalModelArtifactStorage:
    def __init__(self, path_resolver: Callable[[UUID, UUID], Path]):
        self._path_resolver = path_resolver

    def put(self, tenant_id: UUID, model_id: UUID, content: bytes) -> None:
        path = self._path_resolver(tenant_id, model_id)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            with path.open("xb") as stream:
                stream.write(content)
            path.chmod(0o600)
        except OSError as error:
            raise ArtifactStorageError("Model artifact write failed") from error

    def get(self, tenant_id: UUID, model_id: UUID) -> bytes:
        try:
            return self._path_resolver(tenant_id, model_id).read_bytes()
        except FileNotFoundError as error:
            raise FileNotFoundError("Model artifact not found") from error
        except OSError as error:
            raise ArtifactStorageError("Model artifact read failed") from error

    def exists(self, tenant_id: UUID, model_id: UUID) -> bool:
        try:
            return self._path_resolver(tenant_id, model_id).is_file()
        except OSError as error:
            raise ArtifactStorageError("Model artifact metadata is unavailable") from error

    def delete(self, tenant_id: UUID, model_id: UUID) -> None:
        try:
            self._path_resolver(tenant_id, model_id).unlink(missing_ok=True)
        except OSError as error:
            raise ArtifactStorageError("Model artifact cleanup failed") from error


class S3ModelArtifactStorage:
    """S3 adapter; it uses the SDK credential chain and never accepts raw keys."""

    def __init__(self, bucket: str, *, prefix: str, region: str | None = None, client=None):
        if not bucket or not bucket.strip():
            raise ValueError("A model artifact S3 bucket is required")
        self.bucket = bucket.strip()
        self.prefix = prefix.strip("/")
        if client is None:
            try:
                import boto3
            except ImportError as error:
                raise ArtifactStorageError("S3 model storage requires boto3") from error
            client = boto3.client("s3", region_name=region)
        self.client = client

    def _key(self, tenant_id: UUID, model_id: UUID) -> str:
        key = f"tenants/{tenant_id.hex}/models/{model_id.hex}.joblib"
        return f"{self.prefix}/{key}" if self.prefix else key

    @staticmethod
    def _is_missing(error: Exception) -> bool:
        response = getattr(error, "response", None)
        if not isinstance(response, dict):
            return False
        code = response.get("Error", {}).get("Code")
        status = response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        return code in {"404", "NoSuchKey", "NotFound"} or status == 404

    def put(self, tenant_id: UUID, model_id: UUID, content: bytes) -> None:
        try:
            self.client.put_object(
                Bucket=self.bucket,
                Key=self._key(tenant_id, model_id),
                Body=content,
                ContentType="application/x-joblib",
                Metadata={"sha256": hashlib.sha256(content).hexdigest()},
            )
        except Exception as error:
            raise ArtifactStorageError("Model artifact write failed") from error

    def get(self, tenant_id: UUID, model_id: UUID) -> bytes:
        body = None
        try:
            response = self.client.get_object(
                Bucket=self.bucket,
                Key=self._key(tenant_id, model_id),
            )
            body = response["Body"]
            content = body.read()
            if not isinstance(content, bytes):
                raise TypeError("S3 artifact body must be bytes")
            return content
        except Exception as error:
            if self._is_missing(error):
                raise FileNotFoundError("Model artifact not found") from error
            raise ArtifactStorageError("Model artifact read failed") from error
        finally:
            close = getattr(body, "close", None)
            if callable(close):
                close()

    def exists(self, tenant_id: UUID, model_id: UUID) -> bool:
        try:
            self.client.head_object(
                Bucket=self.bucket,
                Key=self._key(tenant_id, model_id),
            )
            return True
        except Exception as error:
            if self._is_missing(error):
                return False
            raise ArtifactStorageError("Model artifact metadata is unavailable") from error

    def delete(self, tenant_id: UUID, model_id: UUID) -> None:
        try:
            self.client.delete_object(
                Bucket=self.bucket,
                Key=self._key(tenant_id, model_id),
            )
        except Exception as error:
            raise ArtifactStorageError("Model artifact cleanup failed") from error


def create_model_artifact_storage(settings, *, local_path_resolver=None) -> ModelArtifactStorage:
    backend = getattr(settings, "model_artifact_backend", "local")
    if backend == "local":
        if local_path_resolver is None:
            root = Path(settings.model_artifact_root).resolve()

            def local_path_resolver(tenant_id: UUID, model_id: UUID) -> Path:
                path = (root / str(tenant_id) / f"{model_id.hex}.joblib").resolve()
                if not path.is_relative_to(root):
                    raise ValueError("Model artifact path escaped its configured root")
                return path

        return LocalModelArtifactStorage(local_path_resolver)
    if backend == "s3":
        return S3ModelArtifactStorage(
            settings.model_artifact_s3_bucket,
            prefix=getattr(settings, "model_artifact_s3_prefix", "enterprise-ai"),
            region=getattr(settings, "model_artifact_s3_region", None),
        )
    raise ValueError("Unsupported model artifact storage backend")
