
import math
import re
from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        populate_by_name=True,
    )

    app_name: str = "Enterprise AI Decision & Automation Platform"
    app_version: str = "0.3.0"
    environment: str = "development"

    database_url: str = Field(alias="DATABASE_URL")

    sql_echo: bool = False

    allow_tenant_registration: bool = Field(
        default=False,
        alias="ALLOW_TENANT_REGISTRATION",
    )

    platform_bootstrap_token: str | None = Field(
        default=None,
        alias="PLATFORM_BOOTSTRAP_TOKEN",
    )

    jwt_secret_key: str = Field(
        alias="JWT_SECRET_KEY",
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-fA-F]{64}$",
    )

    jwt_access_token_expire_minutes: int = Field(
        default=30,
        alias="JWT_ACCESS_TOKEN_EXPIRE_MINUTES",
        ge=5,
        le=1440,
    )

    csv_upload_limit_bytes: int = Field(
        default=10 * 1024 * 1024,
        alias="CSV_UPLOAD_LIMIT_BYTES",
        ge=1024,
    )

    csv_row_limit: int = Field(
        default=10_000,
        alias="CSV_ROW_LIMIT",
        ge=1,
        le=1_000_000,
    )

    approved_database_hosts: str = Field(
        default="",
        alias="APPROVED_DATABASE_HOSTS",
    )

    source_secret_prefix: str = Field(
        default="ETL_SOURCE_SECRET_",
        alias="ETL_SOURCE_SECRET_PREFIX",
    )

    source_secret_bindings: str = Field(
        default="{}",
        alias="ETL_SOURCE_SECRET_BINDINGS",
    )

    allow_private_database_hosts: str = Field(
        default="",
        alias="ALLOW_PRIVATE_DATABASE_HOSTS",
    )

    source_sslmode: str = Field(
        default="verify-full",
        alias="ETL_SOURCE_SSLMODE",
    )

    source_sslrootcert: str | None = Field(
        default=None,
        alias="ETL_SOURCE_SSLROOTCERT",
    )

    knowledge_storage_root: str = Field(
        default="/app/data/knowledge",
        alias="KNOWLEDGE_STORAGE_ROOT",
    )

    knowledge_storage_backend: Literal["local", "s3"] = Field(
        default="local",
        alias="KNOWLEDGE_STORAGE_BACKEND",
    )

    knowledge_s3_bucket: str | None = Field(
        default=None,
        alias="KNOWLEDGE_S3_BUCKET",
    )

    knowledge_s3_prefix: str = Field(
        default="enterprise-ai",
        alias="KNOWLEDGE_S3_PREFIX",
    )

    knowledge_s3_region: str | None = Field(
        default=None,
        alias="KNOWLEDGE_S3_REGION",
    )

    knowledge_max_upload_bytes: int = Field(
        default=10 * 1024 * 1024,
        alias="KNOWLEDGE_MAX_UPLOAD_BYTES",
        ge=1024,
        le=50 * 1024 * 1024,
    )

    embedding_model_name: str = Field(
        default="sentence-transformers/all-MiniLM-L6-v2",
        alias="EMBEDDING_MODEL_NAME",
    )

    embedding_cache_dir: str = Field(
        default="/app/models/artifacts/huggingface",
        alias="EMBEDDING_CACHE_DIR",
    )

    embedding_local_files_only: bool = Field(
        default=False,
        alias="EMBEDDING_LOCAL_FILES_ONLY",
    )

    model_artifact_root: str = Field(
        default="/app/models/artifacts/classifiers",
        alias="MODEL_ARTIFACT_ROOT",
    )

    ollama_base_url: str = Field(
        default="http://host.docker.internal:11434",
        alias="OLLAMA_BASE_URL",
    )

    ollama_model: str = Field(
        default="qwen2.5:3b",
        alias="OLLAMA_MODEL",
    )

    ollama_timeout_seconds: float = Field(
        default=30.0,
        alias="OLLAMA_TIMEOUT_SECONDS",
        ge=1.0,
        le=120.0,
    )

    # Operator-only, provisional default; business owners must validate before production.
    ml_prediction_max_age_hours: float = Field(
        default=24.0,
        alias="ML_PREDICTION_MAX_AGE_HOURS",
        gt=0.0,
        le=24.0 * 365,
        allow_inf_nan=False,
    )

    model_drift_psi_threshold: float = Field(
        default=0.25,
        alias="MODEL_DRIFT_PSI_THRESHOLD",
        gt=0.0,
        le=10.0,
        allow_inf_nan=False,
    )

    @model_validator(mode="after")
    def validate_security_settings(self):
        if self.platform_bootstrap_token == "":
            self.platform_bootstrap_token = None
        if self.platform_bootstrap_token is not None and len(self.platform_bootstrap_token) < 32:
            if self.environment == "development":
                # This optional one-time credential must never take down local
                # sign-in. An invalid token disables bootstrap; the endpoint
                # then fails closed because no valid token is configured.
                self.platform_bootstrap_token = None
            else:
                raise ValueError("PLATFORM_BOOTSTRAP_TOKEN must contain at least 32 characters.")
        if self.knowledge_storage_backend == "s3" and not self.knowledge_s3_bucket:
            raise ValueError(
                "KNOWLEDGE_S3_BUCKET is required when KNOWLEDGE_STORAGE_BACKEND=s3."
            )
        secret_bytes = bytes.fromhex(self.jwt_secret_key)

        if len(set(secret_bytes)) < 16:
            raise ValueError(
                "JWT_SECRET_KEY must contain at least 16 distinct bytes."
            )

        frequencies = {
            value: secret_bytes.count(value)
            for value in set(secret_bytes)
        }
        entropy = -sum(
            (count / len(secret_bytes)) * math.log2(count / len(secret_bytes))
            for count in frequencies.values()
        )

        if entropy < 4.0:
            raise ValueError(
                "JWT_SECRET_KEY has insufficient byte entropy."
            )

        for period in range(1, len(secret_bytes) // 2 + 1):
            if len(secret_bytes) % period == 0 and secret_bytes == (
                secret_bytes[:period] * (len(secret_bytes) // period)
            ):
                raise ValueError(
                    "JWT_SECRET_KEY must not contain a repeated pattern."
                )

        if all(
            value == (secret_bytes[0] + index) % 256
            for index, value in enumerate(secret_bytes)
        ) or all(
            value == (secret_bytes[0] - index) % 256
            for index, value in enumerate(secret_bytes)
        ):
            raise ValueError(
                "JWT_SECRET_KEY must not contain a sequential pattern."
            )

        if not re.fullmatch(r"[A-Z][A-Z0-9_]*_", self.source_secret_prefix):
            raise ValueError(
                "ETL_SOURCE_SECRET_PREFIX must be a non-empty uppercase "
                "environment-variable prefix ending in an underscore."
            )
        if self.source_sslmode not in {"verify-full", "disable"}:
            raise ValueError(
                "ETL_SOURCE_SSLMODE must be verify-full or disable."
            )

        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
