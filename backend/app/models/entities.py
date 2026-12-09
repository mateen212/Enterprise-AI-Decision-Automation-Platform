import enum
import uuid

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)

from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base


JSON_TYPE = JSON().with_variant(JSONB, "postgresql")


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

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    name: Mapped[str] = mapped_column(
        String(200),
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


# --------------------------------------------------
# 12. ML PREDICTIONS
# --------------------------------------------------

class MLPrediction(Base):
    __tablename__ = "ml_predictions"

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
            ["tenant_id", "model_id"],
            [
                "ml_models.tenant_id",
                "ml_models.id",
            ],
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


# --------------------------------------------------
# 13. WORKFLOW RUNS
# --------------------------------------------------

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
        Index(
            "ix_workflow_runs_tenant_status",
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


# --------------------------------------------------
# 15. DECISIONS
# --------------------------------------------------

class Decision(Base):
    __tablename__ = "decisions"

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "id",
            name="uq_decisions_tenant_id",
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


# --------------------------------------------------
# 16. APPROVAL TASKS
# --------------------------------------------------

class ApprovalTask(Base):
    __tablename__ = "approval_tasks"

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


# --------------------------------------------------
# 18. AUTOMATION ACTIONS
# --------------------------------------------------

class AutomationAction(Base):
    __tablename__ = "automation_actions"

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
            ["tenant_id", "decision_id"],
            [
                "decisions.tenant_id",
                "decisions.id",
            ],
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

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
    )