
import math
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        populate_by_name=True,
        hide_input_in_errors=True,
    )

    app_name: str = "Enterprise AI Decision & Automation Platform"
    app_version: str = "0.3.0"
    environment: str = "development"

    database_url: str | None = Field(default=None, alias="DATABASE_URL", repr=False)
    database_host: str | None = Field(default=None, alias="DATABASE_HOST")
    database_port: int = Field(default=5432, alias="DATABASE_PORT", ge=1, le=65535)
    database_name: str | None = Field(default=None, alias="DATABASE_NAME")
    database_username: str | None = Field(default=None, alias="DATABASE_USERNAME", repr=False)
    database_password: SecretStr | None = Field(default=None, alias="DATABASE_PASSWORD", repr=False)
    database_sslmode: Literal["require", "verify-ca", "verify-full"] = Field(
        default="require", alias="DATABASE_SSLMODE"
    )
    database_sslrootcert: str | None = Field(default=None, alias="DATABASE_SSLROOTCERT")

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

    model_artifact_backend: Literal["local", "s3"] = Field(
        default="local",
        alias="MODEL_ARTIFACT_BACKEND",
    )

    model_artifact_s3_bucket: str | None = Field(
        default=None,
        alias="MODEL_ARTIFACT_S3_BUCKET",
    )

    model_artifact_s3_prefix: str = Field(
        default="enterprise-ai",
        alias="MODEL_ARTIFACT_S3_PREFIX",
    )

    model_artifact_s3_region: str | None = Field(
        default=None,
        alias="MODEL_ARTIFACT_S3_REGION",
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

    llm_provider: Literal["ollama", "bedrock"] = Field(
        default="ollama",
        alias="LLM_PROVIDER",
    )

    bedrock_model_id: str | None = Field(default=None, alias="BEDROCK_MODEL_ID")

    bedrock_region: str | None = Field(default=None, alias="BEDROCK_REGION")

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
        database_url = self.database_url
        if database_url:
            try:
                parsed_url = make_url(database_url)
            except Exception:
                raise ValueError("DATABASE_URL is not a valid SQLAlchemy connection URL.") from None
            if parsed_url.drivername.startswith("postgresql"):
                query = dict(parsed_url.query)
                url_sslmode = query.get("sslmode")
                if isinstance(url_sslmode, tuple):
                    url_sslmode = url_sslmode[-1]

                strict_modes = {"verify-ca", "verify-full"}
                effective_sslmode = (
                    self.database_sslmode
                    if self.database_sslmode in strict_modes
                    else url_sslmode or self.database_sslmode
                )
                if effective_sslmode in strict_modes:
                    root_cert = self.database_sslrootcert or query.get("sslrootcert")
                    if isinstance(root_cert, tuple):
                        root_cert = root_cert[-1]
                    root_cert = self._validated_database_root_cert(root_cert)
                    query["sslmode"] = effective_sslmode
                    query["sslrootcert"] = root_cert
                    self.database_url = parsed_url.set(query=query).render_as_string(
                        hide_password=False
                    )

        if not self.database_url:
            if not all((self.database_host, self.database_name, self.database_username, self.database_password)):
                raise ValueError(
                    "Set DATABASE_URL or all of DATABASE_HOST, DATABASE_NAME, "
                    "DATABASE_USERNAME, and DATABASE_PASSWORD."
                )
            query = {"sslmode": self.database_sslmode}
            if self.database_sslmode in {"verify-ca", "verify-full"}:
                query["sslrootcert"] = self._validated_database_root_cert(
                    self.database_sslrootcert
                )
            elif self.database_sslrootcert:
                query["sslrootcert"] = self.database_sslrootcert
            self.database_url = URL.create(
                "postgresql+psycopg",
                username=self.database_username,
                password=self.database_password.get_secret_value(),
                host=self.database_host,
                port=self.database_port,
                database=self.database_name,
                query=query,
            ).render_as_string(hide_password=False)
        if self.environment == "production":
            parsed_database_url = make_url(self.database_url)
            if parsed_database_url.drivername.startswith("postgresql"):
                configured_sslmode = parsed_database_url.query.get("sslmode")
                if isinstance(configured_sslmode, tuple):
                    configured_sslmode = configured_sslmode[-1]
                if configured_sslmode != "verify-full":
                    raise ValueError(
                        "DATABASE_SSLMODE=verify-full is required for production PostgreSQL connections."
                    )
                configured_root_cert = parsed_database_url.query.get("sslrootcert")
                if isinstance(configured_root_cert, tuple):
                    configured_root_cert = configured_root_cert[-1]
                self._validated_database_root_cert(configured_root_cert)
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
        if self.model_artifact_backend == "s3" and not self.model_artifact_s3_bucket:
            raise ValueError(
                "MODEL_ARTIFACT_S3_BUCKET is required when MODEL_ARTIFACT_BACKEND=s3."
            )
        if self.llm_provider == "bedrock" and not self.bedrock_model_id:
            raise ValueError("BEDROCK_MODEL_ID is required when LLM_PROVIDER=bedrock.")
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

    @staticmethod
    def _validated_database_root_cert(root_cert: str | None) -> str:
        if not root_cert:
            raise ValueError(
                "DATABASE_SSLROOTCERT must point to a readable CA bundle when "
                "DATABASE_SSLMODE is verify-ca or verify-full."
            )
        cert_path = Path(root_cert)
        if not cert_path.is_file() or not os.access(cert_path, os.R_OK):
            raise ValueError(
                "DATABASE_SSLROOTCERT must point to an existing, readable CA bundle."
            )
        return str(cert_path)


@lru_cache
def get_settings() -> Settings:
    return Settings()
