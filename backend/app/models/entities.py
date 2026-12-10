import enum
import uuid

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    text,
)

from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column
from pgvector.sqlalchemy import Vector

from backend.app.db.base import Base


JSON_TYPE = JSON().with_variant(JSONB, "postgresql")
BUSINESS_REQUEST_IDENTITY_INDEX = (
    "uq_business_requests_tenant_type_import_identity"
)


def utcnow():
    return datetime.now(timezone.utc)


# --------------------------------------------------
# REQUEST TYPES
# --------------------------------------------------

class RequestType(str, enum.Enum):
    CUSTOMER_COMPLAINT = "customer_complaint"
    PURCHASE_REQUEST = "purchase_request"
    FINANCIAL_TRANSACTION = "financial_transaction"
    EMPLOYEE_REQUEST = "employee_request"
    VENDOR_INVOICE = "vendor_invoice"
    OPERATIONAL_ISSUE = "operational_issue"


class RequestStatus(str, enum.Enum):
    SUBMITTED = "submitted"
    IN_REVIEW = "in_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    COMPLETED = "completed"


# --------------------------------------------------
# 1. TENANTS
# --------------------------------------------------

class Tenant(Base):
    __tablename__ = "tenants"
    __table_args__ = (UniqueConstraint("slug", name="uq_tenants_slug"),)

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    name: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
    )

    slug: Mapped[str] = mapped_column(
        String(80), nullable=False,
        default=lambda: f"tenant-{uuid.uuid4().hex[:12]}",
    )

    timezone: Mapped[str] = mapped_column(
        String(80), nullable=False, default="UTC", server_default="UTC"
    )

    locale: Mapped[str] = mapped_column(
        String(20), nullable=False, default="en", server_default="en"
    )

    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="active",
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
    )


class PlatformAdmin(Base):
    __tablename__ = "platform_admins"
    __table_args__ = (
        CheckConstraint("status IN ('active','suspended')", name="ck_platform_admin_status"),
        UniqueConstraint("bootstrap_key", name="uq_platform_admin_bootstrap_key"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    bootstrap_key: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class TenantInvitation(Base):
    __tablename__ = "tenant_invitations"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["invited_by_platform_admin_id"], ["platform_admins.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "invited_by_user_id"],
            ["users.tenant_id", "users.id"],
        ),
        UniqueConstraint("token_hash", name="uq_tenant_invitations_token_hash"),
        CheckConstraint(
            "(invited_by_platform_admin_id IS NOT NULL) != (invited_by_user_id IS NOT NULL)",
            name="ck_tenant_invitation_single_inviter",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    role_name: Mapped[str] = mapped_column(String(80), nullable=False, default="admin")
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    invited_by_platform_admin_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    invited_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class PlatformAuditEvent(Base):
    __tablename__ = "platform_audit_events"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    actor_admin_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("platform_admins.id")
    )
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    metadata_json: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


# --------------------------------------------------
# 2. USERS
# --------------------------------------------------

class User(Base):
    __tablename__ = "users"

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "email",
            name="uq_users_tenant_email",
        ),
        UniqueConstraint(
            "tenant_id",
            "id",
            name="uq_users_tenant_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            ondelete="CASCADE",
        ),
        Index(
            "ix_users_tenant_status",
            "tenant_id",
            "status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    email: Mapped[str] = mapped_column(
        String(320),
        nullable=False,
    )

    password_hash: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="active",
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
    )


# --------------------------------------------------
# 3. ROLES
# --------------------------------------------------

class Role(Base):
    __tablename__ = "roles"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    name: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
        unique=True,
    )


# --------------------------------------------------
# 4. USER ROLES
# --------------------------------------------------

class UserRole(Base):
    __tablename__ = "user_roles"

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "user_id"],
            ["users.tenant_id", "users.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["role_id"],
            ["roles.id"],
            ondelete="CASCADE",
        ),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
    )

    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
    )


# --------------------------------------------------
# 5. BUSINESS REQUESTS
# --------------------------------------------------

class BusinessRequest(Base):
    __tablename__ = "business_requests"

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "id",
            name="uq_business_requests_tenant_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "submitted_by"],
            ["users.tenant_id", "users.id"],
        ),
        Index(
            "ix_business_requests_tenant_created",
            "tenant_id",
            "created_at",
        ),
        Index(
            "ix_business_requests_tenant_status",
            "tenant_id",
            "status",
        ),
        Index(
            "ix_business_requests_tenant_creator",
            "tenant_id",
            "submitted_by",
        ),
        Index(
            "ix_business_requests_tenant_type",
            "tenant_id",
            "request_type",
        ),
        Index(
            "uq_business_requests_tenant_import_fingerprint",
            "tenant_id",
            "import_fingerprint",
            unique=True,
        ),
        Index(
            BUSINESS_REQUEST_IDENTITY_INDEX,
            "tenant_id",
            "request_type",
            "import_identity_key",
            unique=True,
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    submitted_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    request_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
        default=RequestStatus.SUBMITTED.value,
    )

    payload: Mapped[dict] = mapped_column(
        JSON_TYPE,
        nullable=False,
        default=dict,
    )

    import_fingerprint: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    import_identity_key: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
    )


# --------------------------------------------------
# 6. REQUEST EVENTS
# --------------------------------------------------

class RequestEvent(Base):
    __tablename__ = "request_events"

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "request_id"],
            [
                "business_requests.tenant_id",
                "business_requests.id",
            ],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "actor_user_id"],
            ["users.tenant_id", "users.id"],
        ),
        Index(
            "ix_request_events_tenant_request_created",
            "tenant_id",
            "request_id",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    event_type: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
    )

    event_data: Mapped[dict] = mapped_column(
        JSON_TYPE,
        nullable=False,
        default=dict,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    previous_state: Mapped[str | None] = mapped_column(String(40))
    new_state: Mapped[str | None] = mapped_column(String(40))
    reason: Mapped[str | None] = mapped_column(Text)


# --------------------------------------------------
# 7. REQUEST ATTACHMENTS
# --------------------------------------------------

class RequestAttachment(Base):
    __tablename__ = "request_attachments"

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "request_id"],
            [
                "business_requests.tenant_id",
                "business_requests.id",
            ],
            ondelete="CASCADE",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    storage_key: Mapped[str] = mapped_column(
        String(500),
        nullable=False,
    )

    content_type: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
    )


# --------------------------------------------------
# 8. POLICIES
# --------------------------------------------------

class Policy(Base):
    __tablename__ = "policies"

    __table_args__ = (
        CheckConstraint(
            "(expires_at IS NULL OR expires_at > effective_at)",
            name="ck_policies_effective_expiry",
        ),
        UniqueConstraint(
            "tenant_id",
            "policy_type",
            "version",
            name="uq_policies_tenant_type_version",
        ),
        UniqueConstraint(
            "tenant_id",
            "id",
            name="uq_policies_tenant_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            ondelete="CASCADE",
        ),
        Index(
            "ix_policies_tenant_active",
            "tenant_id",
            "active",
        ),
        Index(
            "uq_policies_tenant_active_type",
            "tenant_id",
            "policy_type",
            unique=True,
            postgresql_where=text("active = true"),
            sqlite_where=text("active = 1"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    policy_type: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
    )

    version: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
    )

    rules: Mapped[dict] = mapped_column(
        JSON_TYPE,
        nullable=False,
        default=dict,
    )

    active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
    )
    effective_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
    )


# --------------------------------------------------
# 9. KNOWLEDGE DOCUMENTS
# --------------------------------------------------

class KnowledgeDocument(Base):
    __tablename__ = "knowledge_documents"

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "id",
            name="uq_knowledge_documents_tenant_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            ondelete="CASCADE",
        ),
        Index(
            "ix_knowledge_documents_tenant_status",
            "tenant_id",
            "status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    title: Mapped[str] = mapped_column(
        String(300),
        nullable=False,
    )

    version: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="pending",
    )

    storage_key: Mapped[str | None] = mapped_column(
        String(500),
    )

    embedding_model: Mapped[str | None] = mapped_column(
        String(200),
    )

    failure_reason: Mapped[str | None] = mapped_column(
        Text,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
    )


# --------------------------------------------------
# 10. KNOWLEDGE CHUNKS
# --------------------------------------------------

class KnowledgeChunk(Base):
    __tablename__ = "knowledge_chunks"

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            [
                "knowledge_documents.tenant_id",
                "knowledge_documents.id",
            ],
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "tenant_id",
            "document_id",
            "chunk_index",
            name="uq_knowledge_chunks_position",
        ),
        Index(
            "ix_knowledge_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
            postgresql_where=text("embedding IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    chunk_reference: Mapped[str] = mapped_column(
        String(500),
        nullable=False,
    )

    chunk_index: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    content_hash: Mapped[str | None] = mapped_column(
        String(128),
    )

    content: Mapped[str | None] = mapped_column(
        Text,
    )

    embedding: Mapped[list[float] | None] = mapped_column(
        Vector(384),
    )


# --------------------------------------------------
# 11. ML MODELS
# --------------------------------------------------

class MLModel(Base):
    __tablename__ = "ml_models"

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "id",
            name="uq_ml_models_tenant_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            ondelete="CASCADE",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    task_type: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
    )

    model_name: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )

    version: Mapped[str] = mapped_column(
        String(60),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="registered",
    )

    metadata_json: Mapped[dict] = mapped_column(
        "metadata",
        JSON_TYPE,
        nullable=False,
        default=dict,
    )

    artifact_key: Mapped[str | None] = mapped_column(
        String(500),
    )

    training_data_hash: Mapped[str | None] = mapped_column(
        String(64),
    )

    metrics_json: Mapped[dict | None] = mapped_column(
        JSON_TYPE,
    )

    trained_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )

    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
    )


# --------------------------------------------------
# 12. ML PREDICTIONS
# --------------------------------------------------

class MLPrediction(Base):
    __tablename__ = "ml_predictions"

    __table_args__ = (
        CheckConstraint(
            "(confidence IS NULL OR (confidence >= 0 AND confidence <= 1))",
            name="ck_ml_predictions_confidence",
        ),
        CheckConstraint(
            "payload_hash IS NULL OR payload_hash ~ '^[0-9a-f]{64}$'",
            name="ck_ml_predictions_payload_hash",
        ).ddl_if(dialect="postgresql"),
        CheckConstraint(
            "created_at_provenance IN ('unknown','application_prediction')",
            name="ck_ml_predictions_timestamp_provenance",
        ),
        CheckConstraint(
            "NOT created_at_verified OR "
            "(created_at IS NOT NULL AND created_at_provenance = 'application_prediction')",
            name="ck_ml_predictions_timestamp_verified",
        ),
        UniqueConstraint(
            "tenant_id",
            "workflow_run_id",
            name="uq_ml_predictions_tenant_workflow_run",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "request_id"],
            [
                "business_requests.tenant_id",
                "business_requests.id",
            ],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "model_id"],
            [
                "ml_models.tenant_id",
                "ml_models.id",
            ],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "workflow_run_id"],
            ["workflow_runs.tenant_id", "workflow_runs.id"],
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    workflow_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    payload_hash: Mapped[str | None] = mapped_column(String(64))

    model_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    prediction: Mapped[str] = mapped_column(
        String(300),
        nullable=False,
    )

    confidence: Mapped[float | None] = mapped_column(
        Float,
    )

    features_summary: Mapped[dict] = mapped_column(
        JSON_TYPE,
        nullable=False,
        default=dict,
    )

    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        nullable=False,
    )

    created_at_verified: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )

    created_at_provenance: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="unknown",
        server_default="unknown",
    )


class LLMAnalysis(Base):
    __tablename__ = "llm_analyses"

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "id",
            name="uq_llm_analyses_tenant_id",
        ),
        UniqueConstraint(
            "tenant_id",
            "workflow_run_id",
            name="uq_llm_analyses_tenant_workflow_run",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "request_id"],
            [
                "business_requests.tenant_id",
                "business_requests.id",
            ],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "workflow_run_id"],
            ["workflow_runs.tenant_id", "workflow_runs.id"],
        ),
        Index(
            "ix_llm_analyses_tenant_request_created",
            "tenant_id",
            "request_id",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    workflow_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    provider_name: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
    )

    model_name: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )

    prompt_version: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
    )

    result_json: Mapped[dict] = mapped_column(
        JSON_TYPE,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
    )


class MLModelDeployment(Base):
    __tablename__ = "ml_model_deployments"

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "model_id"],
            ["ml_models.tenant_id", "ml_models.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            ondelete="CASCADE",
        ),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
    )

    task_type: Mapped[str] = mapped_column(
        String(80),
        primary_key=True,
    )

    model_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )


# --------------------------------------------------
# 13. WORKFLOW RUNS
# --------------------------------------------------

class WorkflowDefinition(Base):
    __tablename__ = "workflow_definitions"

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "id",
            name="uq_workflow_definitions_tenant_id",
        ),
        UniqueConstraint(
            "tenant_id",
            "name",
            "version",
            name="uq_workflow_definitions_tenant_name_version",
        ),
        ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            ondelete="CASCADE",
        ),
        Index(
            "ix_workflow_definitions_tenant_enabled",
            "tenant_id",
            "enabled",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    workflow_type: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    version: Mapped[str] = mapped_column(String(40), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    configuration: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "id",
            name="uq_workflow_runs_tenant_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "request_id"],
            [
                "business_requests.tenant_id",
                "business_requests.id",
            ],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "created_by"],
            ["users.tenant_id", "users.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "workflow_definition_id"],
            [
                "workflow_definitions.tenant_id",
                "workflow_definitions.id",
            ],
        ),
        Index(
            "ix_workflow_runs_tenant_status",
            "tenant_id",
            "status",
        ),
        UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_workflow_runs_tenant_idempotency",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    workflow_type: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="queued",
    )

    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )

    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )
    workflow_definition_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    execution_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    current_step: Mapped[str | None] = mapped_column(String(80))
    failure_reason: Mapped[str | None] = mapped_column(Text)
    metadata_json: Mapped[dict] = mapped_column(
        "metadata",
        JSON_TYPE,
        nullable=False,
        default=dict,
    )


class WorkflowEvent(Base):
    __tablename__ = "workflow_events"

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "workflow_run_id"],
            ["workflow_runs.tenant_id", "workflow_runs.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "actor_user_id"],
            ["users.tenant_id", "users.id"],
        ),
        UniqueConstraint(
            "tenant_id",
            "workflow_run_id",
            "event_sequence",
            name="uq_workflow_events_run_sequence",
        ),
        Index(
            "ix_workflow_events_tenant_run_created",
            "tenant_id",
            "workflow_run_id",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    workflow_run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    event_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    event_type: Mapped[str] = mapped_column(String(80), nullable=False)
    from_state: Mapped[str | None] = mapped_column(String(30))
    to_state: Mapped[str | None] = mapped_column(String(30))
    step_key: Mapped[str | None] = mapped_column(String(80))
    correlation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    event_data: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
    )


# --------------------------------------------------
# 14. AGENT TASKS
# --------------------------------------------------

class AgentTask(Base):
    __tablename__ = "agent_tasks"

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "workflow_run_id"],
            [
                "workflow_runs.tenant_id",
                "workflow_runs.id",
            ],
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "tenant_id",
            "workflow_run_id",
            "task_type",
            name="uq_agent_tasks_run_step",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    workflow_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    task_type: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="queued",
    )

    output: Mapped[dict] = mapped_column(
        JSON_TYPE,
        nullable=False,
        default=dict,
    )
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    execution_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_reason: Mapped[str | None] = mapped_column(Text)


# --------------------------------------------------
# 15. DECISIONS
# --------------------------------------------------

class Decision(Base):
    __tablename__ = "decisions"

    __table_args__ = (
        CheckConstraint(
            "authorization_status IN ('authoritative','superseded','revoked')",
            name="ck_decisions_authorization_status",
        ),
        CheckConstraint(
            "(payload_hash IS NULL OR length(payload_hash) = 64) AND "
            "(authorization_status != 'authoritative' OR payload_hash IS NOT NULL)",
            name="ck_decisions_payload_hash",
        ),
        UniqueConstraint(
            "tenant_id",
            "id",
            name="uq_decisions_tenant_id",
        ),
        UniqueConstraint(
            "tenant_id",
            "workflow_run_id",
            name="uq_decisions_tenant_workflow_run",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "request_id"],
            [
                "business_requests.tenant_id",
                "business_requests.id",
            ],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "workflow_run_id"],
            [
                "workflow_runs.tenant_id",
                "workflow_runs.id",
            ],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "policy_id"],
            [
                "policies.tenant_id",
                "policies.id",
            ],
            name="fk_decisions_tenant_policy",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    workflow_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
    )

    outcome: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
    )

    rule_version: Mapped[str] = mapped_column(
        String(60),
        nullable=False,
    )

    explanation: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
    )
    policy_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    policy_version: Mapped[str | None] = mapped_column(String(40))
    policy_snapshot: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False, default=dict)
    evidence_snapshot: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False, default=dict)
    payload_hash: Mapped[str | None] = mapped_column(String(64))
    authorization_status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="authoritative",
    )
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# --------------------------------------------------
# 16. APPROVAL TASKS
# --------------------------------------------------

class ApprovalTask(Base):
    __tablename__ = "approval_tasks"

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','assigned','escalated','approved','rejected','expired','cancelled')",
            name="ck_approval_tasks_status",
        ),
        CheckConstraint(
            "(payload_hash IS NULL OR length(payload_hash) = 64) AND "
            "(status NOT IN ('pending','assigned','escalated','approved') "
            "OR payload_hash IS NOT NULL)",
            name="ck_approval_tasks_payload_hash",
        ),
        UniqueConstraint(
            "tenant_id",
            "decision_id",
            name="uq_approval_tasks_tenant_decision",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "request_id"],
            [
                "business_requests.tenant_id",
                "business_requests.id",
            ],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "decision_id"],
            [
                "decisions.tenant_id",
                "decisions.id",
            ],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "assigned_to"],
            [
                "users.tenant_id",
                "users.id",
            ],
        ),
        Index(
            "ix_approval_tasks_tenant_status",
            "tenant_id",
            "status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    decision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
    )

    assigned_to: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
    )

    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="pending",
    )

    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )
    comments: Mapped[str | None] = mapped_column(Text)
    due_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    escalation_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    payload_hash: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
    )


# --------------------------------------------------
# 17. INTEGRATIONS
# --------------------------------------------------

class Integration(Base):
    __tablename__ = "integrations"

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "id",
            name="uq_integrations_tenant_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            ondelete="CASCADE",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    provider: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="disconnected",
    )

    secret_reference: Mapped[str | None] = mapped_column(
        String(500),
    )

    name: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
        default="Integration",
    )

    config: Mapped[dict] = mapped_column(
        JSON_TYPE,
        nullable=False,
        default=dict,
    )


# --------------------------------------------------
# 17A. IMPORT JOBS AND ERRORS
# --------------------------------------------------

class ImportJob(Base):
    __tablename__ = "import_jobs"

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "id",
            name="uq_import_jobs_tenant_id",
        ),
        UniqueConstraint(
            "tenant_id",
            "retry_of_id",
            name="uq_import_jobs_tenant_retry_of",
        ),
        ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "created_by"],
            ["users.tenant_id", "users.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            ["integrations.tenant_id", "integrations.id"],
            ondelete="SET NULL",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "retry_of_id"],
            ["import_jobs.tenant_id", "import_jobs.id"],
            ondelete="CASCADE",
        ),
        Index(
            "ix_import_jobs_tenant_status",
            "tenant_id",
            "status",
        ),
        Index(
            "ix_import_jobs_tenant_created",
            "tenant_id",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    integration_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    retry_of_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    source_type: Mapped[str] = mapped_column(String(30), nullable=False)
    source_name: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="pending")
    mapping: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False, default=dict)
    request_type: Mapped[str] = mapped_column(String(50), nullable=False)
    source_metadata: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False, default=dict)
    total_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    valid_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    inserted_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skipped_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rejected_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_summary: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False, default=dict)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
    )


class ImportError(Base):
    __tablename__ = "import_errors"

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "import_id"],
            ["import_jobs.tenant_id", "import_jobs.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            ondelete="CASCADE",
        ),
        Index(
            "ix_import_errors_tenant_import",
            "tenant_id",
            "import_id",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    import_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    field_name: Mapped[str | None] = mapped_column(String(200))
    error_code: Mapped[str] = mapped_column(String(100), nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    source_value: Mapped[str | None] = mapped_column(Text)


# --------------------------------------------------
# 18. AUTOMATION ACTIONS
# --------------------------------------------------

class AutomationAction(Base):
    __tablename__ = "automation_actions"

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','completed','failed','uncertain','cancelled')",
            name="ck_automation_actions_status",
        ),
        CheckConstraint(
            "(payload_hash IS NULL OR length(payload_hash) = 64) AND "
            "(status = 'cancelled' OR payload_hash IS NOT NULL)",
            name="ck_automation_actions_payload_hash",
        ),
        Index(
            "ix_automation_actions_tenant_request_action",
            "tenant_id",
            "request_id",
            "action_type",
        ),
        UniqueConstraint(
            "tenant_id",
            "request_id",
            "action_type",
            name="uq_automation_actions_tenant_request_action",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "request_id"],
            [
                "business_requests.tenant_id",
                "business_requests.id",
            ],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "decision_id"],
            [
                "decisions.tenant_id",
                "decisions.id",
            ],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "policy_id"],
            [
                "policies.tenant_id",
                "policies.id",
            ],
            name="fk_automation_actions_tenant_policy",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            [
                "integrations.tenant_id",
                "integrations.id",
            ],
        ),
        UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_automation_actions_idempotency",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    decision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
    )

    integration_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
    )

    action_type: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    idempotency_key: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="pending",
    )

    result: Mapped[dict] = mapped_column(
        JSON_TYPE,
        nullable=False,
        default=dict,
    )
    workflow_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    policy_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    policy_version: Mapped[str | None] = mapped_column(String(40))
    approval_task_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    payload_hash: Mapped[str | None] = mapped_column(String(64))
    authorization_snapshot: Mapped[dict] = mapped_column(
        JSON_TYPE,
        nullable=False,
        default=dict,
    )


# --------------------------------------------------
# 19. AUDIT LOGS
# --------------------------------------------------

class AuditLog(Base):
    __tablename__ = "audit_logs"

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "actor_user_id"],
            [
                "users.tenant_id",
                "users.id",
            ],
        ),
        Index(
            "ix_audit_logs_tenant_created",
            "tenant_id",
            "created_at",
        ),
        Index(
            "ix_audit_logs_tenant_entity",
            "tenant_id",
            "entity_type",
            "entity_id",
        ),
        Index(
            "ix_audit_logs_tenant_event_created",
            "tenant_id",
            "event_type",
            "created_at",
        ),
        Index(
            "ix_audit_logs_tenant_request_created",
            "tenant_id",
            "request_id",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
    )

    entity_type: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    action: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    metadata_json: Mapped[dict] = mapped_column(
        "metadata",
        JSON_TYPE,
        nullable=False,
        default=dict,
    )

    correlation_id: Mapped[str | None] = mapped_column(
        String(100),
    )

    event_type: Mapped[str] = mapped_column(String(120), nullable=False, default="legacy")
    request_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    workflow_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    decision_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    approval_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    automation_action_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    outcome: Mapped[str | None] = mapped_column(String(40))
    source: Mapped[str] = mapped_column(String(80), nullable=False, default="legacy")
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
    )


class VerifiedFeedback(Base):
    __tablename__ = "verified_feedback"
    __table_args__ = (
        UniqueConstraint("tenant_id", "request_id", name="uq_feedback_tenant_request"),
        ForeignKeyConstraint(["tenant_id", "request_id"], ["business_requests.tenant_id", "business_requests.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["tenant_id", "verified_by"], ["users.tenant_id", "users.id"]),
        Index("ix_feedback_tenant_verified_created", "tenant_id", "verified", "verified_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    label: Mapped[str] = mapped_column(String(30), nullable=False)
    provenance: Mapped[str] = mapped_column(String(50), nullable=False)
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    verified_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class ModelDataset(Base):
    __tablename__ = "model_datasets"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_model_datasets_tenant_id"),
        ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["tenant_id", "created_by"], ["users.tenant_id", "users.id"]),
        Index("ix_model_datasets_tenant_created", "tenant_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    version: Mapped[str] = mapped_column(String(60), nullable=False)
    snapshot_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    train_count: Mapped[int] = mapped_column(Integer, nullable=False)
    validation_count: Mapped[int] = mapped_column(Integer, nullable=False)
    test_count: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot_json: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class ModelPromotionApproval(Base):
    __tablename__ = "model_promotion_approvals"
    __table_args__ = (
        UniqueConstraint("tenant_id", "model_id", name="uq_model_promotion_tenant_model"),
        ForeignKeyConstraint(["tenant_id", "model_id"], ["ml_models.tenant_id", "ml_models.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["tenant_id", "requested_by"], ["users.tenant_id", "users.id"], name="fk_model_promotion_requested_user"),
        ForeignKeyConstraint(["tenant_id", "resolved_by"], ["users.tenant_id", "users.id"], name="fk_model_promotion_resolved_user"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    model_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    dataset_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    requested_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="pending")
    evaluation_json: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ModelTrainingJob(Base):
    __tablename__ = "model_training_jobs"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_model_training_jobs_tenant_id"),
        ForeignKeyConstraint(["tenant_id", "dataset_id"], ["model_datasets.tenant_id", "model_datasets.id"]),
        ForeignKeyConstraint(["tenant_id", "requested_by"], ["users.tenant_id", "users.id"]),
        ForeignKeyConstraint(["tenant_id", "model_id"], ["ml_models.tenant_id", "ml_models.id"]),
        CheckConstraint("status IN ('pending','running','completed','failed')", name="ck_model_training_jobs_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    dataset_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    model_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    requested_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="pending")
    feature_schema_version: Mapped[str] = mapped_column(String(40), nullable=False, default="purchase-risk-features-v1")
    configuration_json: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False, default=dict)
    error_category: Mapped[str | None] = mapped_column(String(80))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class ModelDriftReport(Base):
    __tablename__ = "model_drift_reports"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "model_id"], ["ml_models.tenant_id", "ml_models.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["tenant_id", "created_by"], ["users.tenant_id", "users.id"]),
        Index("ix_model_drift_tenant_model_created", "tenant_id", "model_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    model_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    observed_count: Mapped[int] = mapped_column(Integer, nullable=False)
    baseline_distribution: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False)
    observed_distribution: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False)
    psi: Mapped[float] = mapped_column(Float, nullable=False)
    threshold: Mapped[float] = mapped_column(Float, nullable=False)
    recommendation: Mapped[str] = mapped_column(String(40), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
