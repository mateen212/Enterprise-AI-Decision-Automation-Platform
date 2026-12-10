from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
import math
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.knowledge.service import (
    EmbeddingUnavailable,
    KnowledgeSearchUnavailable,
    retrieve_chunks,
)
from backend.app.llm.provider import LLMProviderError
from backend.app.llm.service import (
    AnalysisUnavailable,
    analyze_purchase_request,
    create_provider,
)
from backend.app.ml.service import (
    ModelArtifactUnavailable,
    ModelConfigurationError,
    ModelUnavailable,
    predict_purchase_request,
)
from backend.app.identity.service import get_user_roles
from backend.app.models import (
    AgentTask,
    AuditLog,
    BusinessRequest,
    KnowledgeChunk,
    KnowledgeDocument,
    MLModel,
    MLPrediction,
    Policy,
    RequestEvent,
    Tenant,
    User,
    WorkflowDefinition,
    WorkflowEvent,
    WorkflowRun,
)


WORKFLOW_TYPE = "purchase_request"
WORKFLOW_NAME = "purchase-request"
WORKFLOW_VERSION = "1.0"
MAX_STEP_ATTEMPTS = 3
RECOVERY_MIN_AGE = timedelta(minutes=10)
RETRYABLE_STEPS = frozenset(
    {"ml_prediction", "knowledge_retrieval", "llm_analysis"}
)
STEP_ORDER = (
    "request_validation",
    "tenant_context",
    "ml_prediction",
    "knowledge_retrieval",
    "llm_analysis",
    "decision_handoff",
)
WORKFLOW_TRANSITIONS = {
    "queued": frozenset({"running", "cancelled"}),
    "running": frozenset(
        {"ready_for_decision", "review_required", "failed", "cancelled"}
    ),
    "review_required": frozenset({"running", "cancelled"}),
    "failed": frozenset({"running", "cancelled"}),
    "ready_for_decision": frozenset(),
    "cancelled": frozenset(),
}

logger = logging.getLogger(__name__)


class WorkflowNotFound(LookupError):
    pass


class WorkflowForbidden(PermissionError):
    pass


class WorkflowConflict(ValueError):
    pass


class WorkflowStepFailure(RuntimeError):
    def __init__(self, code: str, *, terminal: bool = False):
        super().__init__(code)
        self.code = code
        self.terminal = terminal


class WorkflowExecutionFailure(RuntimeError):
    pass


@dataclass(frozen=True)
class StepOutcome:
    status: str
    output: dict


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _verify_active_actor(
    db: Session,
    tenant_id: UUID,
    actor_user_id: UUID,
) -> tuple[User, set[str]]:
    tenant = db.scalar(
        select(Tenant).where(
            Tenant.id == tenant_id,
            Tenant.status == "active",
        )
    )
    if tenant is None:
        raise WorkflowForbidden("Tenant is inactive")
    actor = db.scalar(
        select(User).where(
            User.tenant_id == tenant_id,
            User.id == actor_user_id,
            User.status == "active",
        )
    )
    if actor is None:
        raise WorkflowForbidden("Actor is inactive or outside the tenant")
    return actor, set(get_user_roles(db, actor.id, tenant_id))


def _transition(run: WorkflowRun, next_status: str) -> str:
    current_status = run.status
    if next_status not in WORKFLOW_TRANSITIONS.get(current_status, frozenset()):
        raise WorkflowConflict(
            f"Cannot transition workflow from {current_status} to {next_status}"
        )
    run.status = next_status
    return current_status


def _event(
    db: Session,
    run: WorkflowRun,
    event_type: str,
    *,
    actor_user_id: UUID | None = None,
    from_state: str | None = None,
    to_state: str | None = None,
    step_key: str | None = None,
    correlation_id: UUID,
    event_data: dict | None = None,
) -> None:
    last_sequence = db.scalar(
        select(func.max(WorkflowEvent.event_sequence)).where(
            WorkflowEvent.tenant_id == run.tenant_id,
            WorkflowEvent.workflow_run_id == run.id,
        )
    )
    db.add(
        WorkflowEvent(
            tenant_id=run.tenant_id,
            workflow_run_id=run.id,
            event_sequence=(last_sequence or 0) + 1,
            actor_user_id=actor_user_id,
            event_type=event_type,
            from_state=from_state,
            to_state=to_state,
            step_key=step_key,
            correlation_id=correlation_id,
            event_data=event_data or {},
        )
    )


def _audit(
    db: Session,
    run: WorkflowRun,
    actor_user_id: UUID | None,
    action: str,
    metadata: dict | None = None,
) -> None:
    db.add(
        AuditLog(
            tenant_id=run.tenant_id,
            actor_user_id=actor_user_id,
            entity_type="workflow_run",
            entity_id=run.id,
            action=action,
            metadata_json=metadata or {},
        )
    )


def _get_or_create_definition(db: Session, tenant_id: UUID) -> WorkflowDefinition:
    statement = select(WorkflowDefinition).where(
        WorkflowDefinition.tenant_id == tenant_id,
        WorkflowDefinition.name == WORKFLOW_NAME,
        WorkflowDefinition.version == WORKFLOW_VERSION,
    )
    definition = db.scalar(statement)
    if definition is not None:
        if not definition.enabled or definition.workflow_type != WORKFLOW_TYPE:
            raise WorkflowConflict("The purchase workflow definition is disabled")
        return definition

    definition_id = uuid4()
    now = _utcnow()
    values = {
        "id": definition_id,
        "tenant_id": tenant_id,
        "name": WORKFLOW_NAME,
        "workflow_type": WORKFLOW_TYPE,
        "description": "Code-defined purchase request workflow",
        "version": WORKFLOW_VERSION,
        "enabled": True,
        "configuration": {"steps": list(STEP_ORDER), "version": WORKFLOW_VERSION},
        "created_at": now,
        "updated_at": now,
    }
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        db.execute(
            pg_insert(WorkflowDefinition)
            .values(**values)
            .on_conflict_do_nothing(
                index_elements=["tenant_id", "name", "version"]
            )
        )
    elif dialect == "sqlite":
        db.execute(
            sqlite_insert(WorkflowDefinition)
            .values(**values)
            .on_conflict_do_nothing(
                index_elements=["tenant_id", "name", "version"]
            )
        )
    else:
        db.add(WorkflowDefinition(**values))
        db.flush()

    definition = db.scalar(statement)
    if definition is None:
        raise WorkflowExecutionFailure("Workflow definition could not be loaded")
    if not definition.enabled or definition.workflow_type != WORKFLOW_TYPE:
        raise WorkflowConflict("The purchase workflow definition is disabled")
    return definition


def create_purchase_workflow(
    db: Session,
    tenant_id: UUID,
    request_id: UUID,
    actor_user_id: UUID,
    *,
    is_admin: bool = False,
) -> tuple[WorkflowRun, bool]:
    _, actor_roles = _verify_active_actor(db, tenant_id, actor_user_id)
    is_admin = "admin" in actor_roles
    request = db.scalar(
        select(BusinessRequest)
        .where(
            BusinessRequest.tenant_id == tenant_id,
            BusinessRequest.id == request_id,
        )
        .with_for_update()
    )
    if request is None:
        raise WorkflowNotFound("Business request not found")
    if request.submitted_by != actor_user_id and not is_admin:
        raise WorkflowForbidden("Only the request owner or a tenant admin may start it")
    if request.request_type != WORKFLOW_TYPE:
        raise WorkflowConflict("Only purchase requests can use this workflow")

    idempotency_key = f"{WORKFLOW_NAME}:{request.id}"
    existing = db.scalar(
        select(WorkflowRun)
        .where(
            WorkflowRun.tenant_id == tenant_id,
            WorkflowRun.idempotency_key == idempotency_key,
        )
        .with_for_update()
    )
    if existing is not None:
        db.rollback()
        return existing, False
    if request.status not in {"submitted", "in_review"}:
        raise WorkflowConflict("Request status does not allow workflow start")

    definition = _get_or_create_definition(db, tenant_id)
    try:
        run = WorkflowRun(
            tenant_id=tenant_id,
            request_id=request.id,
            workflow_type=WORKFLOW_TYPE,
            status="queued",
            workflow_definition_id=definition.id,
            created_by=actor_user_id,
            idempotency_key=idempotency_key,
            metadata_json={"workflow_version": WORKFLOW_VERSION},
        )
        if request.status == "submitted":
            request.status = "in_review"
            db.add(
                RequestEvent(
                    tenant_id=tenant_id,
                    request_id=request.id,
                    actor_user_id=actor_user_id,
                    event_type="workflow_started",
                    event_data={"workflow_version": WORKFLOW_VERSION},
                    previous_state="submitted",
                    new_state="in_review",
                )
            )
        db.add(run)
        db.flush()
        correlation_id = uuid4()
        _event(
            db,
            run,
            "workflow_created",
            actor_user_id=actor_user_id,
            to_state="queued",
            correlation_id=correlation_id,
            event_data={"workflow_version": WORKFLOW_VERSION},
        )
        _audit(
            db,
            run,
            actor_user_id,
            "workflow_created",
            {"request_id": str(request.id), "workflow_version": WORKFLOW_VERSION},
        )
        db.commit()
        db.refresh(run)
    except IntegrityError:
        db.rollback()
        concurrent_run = db.scalar(
            select(WorkflowRun).where(
                WorkflowRun.tenant_id == tenant_id,
                WorkflowRun.idempotency_key == idempotency_key,
            )
        )
        if concurrent_run is None:
            raise
        return concurrent_run, False
    return run, True


def _task_map(db: Session, run: WorkflowRun) -> dict[str, AgentTask]:
    tasks = db.scalars(
        select(AgentTask).where(
            AgentTask.tenant_id == run.tenant_id,
            AgentTask.workflow_run_id == run.id,
        )
    ).all()
    return {task.task_type: task for task in tasks}


def _request_for_run(db: Session, run: WorkflowRun) -> BusinessRequest:
    request = db.scalar(
        select(BusinessRequest).where(
            BusinessRequest.tenant_id == run.tenant_id,
            BusinessRequest.id == run.request_id,
        )
    )
    if request is None:
        raise WorkflowStepFailure("request_unavailable", terminal=True)
    return request


def _load_prediction_context(
    db: Session,
    run: WorkflowRun,
    request: BusinessRequest,
    tasks: dict[str, AgentTask],
) -> tuple[BusinessRequest, MLPrediction, MLModel]:
    task = tasks.get("ml_prediction")
    output = task.output if task is not None else {}
    prediction_id = output.get("prediction_id")
    if not prediction_id:
        raise WorkflowStepFailure("prediction_unavailable")
    try:
        prediction_uuid = UUID(prediction_id)
    except (TypeError, ValueError) as error:
        raise WorkflowStepFailure("prediction_unavailable") from error
    prediction = db.scalar(
        select(MLPrediction).where(
            MLPrediction.tenant_id == run.tenant_id,
            MLPrediction.request_id == request.id,
            MLPrediction.workflow_run_id == run.id,
            MLPrediction.id == prediction_uuid,
        )
    )
    if prediction is None:
        raise WorkflowStepFailure("prediction_unavailable")
    model = db.scalar(
        select(MLModel).where(
            MLModel.tenant_id == run.tenant_id,
            MLModel.id == prediction.model_id,
        )
    )
    if model is None:
        raise WorkflowStepFailure("prediction_model_unavailable")
    return request, prediction, model


def _load_retrieved_chunks(
    db: Session,
    run: WorkflowRun,
    tasks: dict[str, AgentTask],
) -> list[dict]:
    task = tasks.get("knowledge_retrieval")
    output = task.output if task is not None else {}
    raw_ids = output.get("chunk_ids", [])
    if not isinstance(raw_ids, list) or not raw_ids:
        raise WorkflowStepFailure("knowledge_evidence_unavailable")
    try:
        chunk_ids = [UUID(value) for value in raw_ids]
    except (TypeError, ValueError) as error:
        raise WorkflowStepFailure("knowledge_evidence_unavailable") from error

    rows = db.execute(
        select(KnowledgeChunk, KnowledgeDocument)
        .join(
            KnowledgeDocument,
            (KnowledgeDocument.tenant_id == KnowledgeChunk.tenant_id)
            & (KnowledgeDocument.id == KnowledgeChunk.document_id),
        )
        .where(
            KnowledgeChunk.tenant_id == run.tenant_id,
            KnowledgeChunk.id.in_(chunk_ids),
            KnowledgeDocument.status == "indexed",
        )
    ).all()
    by_id = {}
    for chunk, document in rows:
        by_id[chunk.id] = {
            "chunk_id": chunk.id,
            "document_id": document.id,
            "title": document.title,
            "version": document.version,
            "chunk_index": chunk.chunk_index,
            "content": chunk.content,
        }
    if len(by_id) != len(chunk_ids):
        raise WorkflowStepFailure("knowledge_evidence_unavailable")
    return [by_id[chunk_id] for chunk_id in chunk_ids]


def _perform_step(
    db: Session,
    run: WorkflowRun,
    step_key: str,
    provider=None,
) -> StepOutcome:
    request = _request_for_run(db, run)
    tasks = _task_map(db, run)

    if step_key == "request_validation":
        payload = request.payload
        title = payload.get("title")
        description = payload.get("description")
        amount = payload.get("amount")
        try:
            numeric_amount = float(amount)
        except (TypeError, ValueError, OverflowError) as error:
            raise WorkflowStepFailure(
                "invalid_purchase_request",
                terminal=True,
            ) from error
        if (
            request.request_type != WORKFLOW_TYPE
            or not isinstance(title, str)
            or not title.strip()
            or not isinstance(description, str)
            or not description.strip()
            or isinstance(amount, bool)
            or not math.isfinite(numeric_amount)
            or numeric_amount <= 0
        ):
            raise WorkflowStepFailure("invalid_purchase_request", terminal=True)
        return StepOutcome(
            "completed",
            {
                "request_type": request.request_type,
                "request_status": request.status,
            },
        )

    if step_key == "tenant_context":
        policies = db.scalars(
            select(Policy)
            .where(
                Policy.tenant_id == run.tenant_id,
                Policy.active.is_(True),
                Policy.policy_type == WORKFLOW_TYPE,
            )
            .order_by(Policy.version, Policy.id)
        ).all()
        return StepOutcome(
            "completed",
            {
                "active_policy_refs": [
                    {"policy_id": str(policy.id), "version": policy.version}
                    for policy in policies
                ]
            },
        )

    if step_key == "ml_prediction":
        try:
            _, prediction, model = predict_purchase_request(
                db,
                run.tenant_id,
                request.id,
                workflow_run_id=run.id,
            )
        except ModelUnavailable:
            return StepOutcome("skipped", {"reason": "model_not_deployed"})
        except ModelConfigurationError:
            return StepOutcome("skipped", {"reason": "model_input_unavailable"})
        except ModelArtifactUnavailable as error:
            raise WorkflowStepFailure("model_artifact_unavailable") from error
        return StepOutcome(
            "completed",
            {
                "prediction_id": str(prediction.id),
                "model_id": str(model.id),
                "model_version": model.version,
                "label": prediction.prediction,
                "confidence": prediction.confidence,
            },
        )

    if step_key == "knowledge_retrieval":
        query = " ".join(
            str(request.payload.get(field, ""))
            for field in ("title", "description", "category", "vendor")
        ).strip()[:2000]
        if not query:
            return StepOutcome("skipped", {"reason": "request_not_searchable"})
        try:
            chunks = retrieve_chunks(db, run.tenant_id, query, limit=5)
        except (EmbeddingUnavailable, KnowledgeSearchUnavailable):
            return StepOutcome("skipped", {"reason": "knowledge_unavailable"})
        if not chunks:
            return StepOutcome("skipped", {"reason": "no_tenant_evidence"})
        return StepOutcome(
            "completed",
            {
                "chunk_ids": [str(chunk["chunk_id"]) for chunk in chunks],
                "document_ids": list(
                    dict.fromkeys(str(chunk["document_id"]) for chunk in chunks)
                ),
                "chunk_count": len(chunks),
            },
        )

    if step_key == "llm_analysis":
        settings = get_settings()
        if not settings.ollama_base_url.strip() or not settings.ollama_model.strip():
            return StepOutcome("skipped", {"reason": "provider_not_configured"})
        prediction_task = tasks.get("ml_prediction")
        knowledge_task = tasks.get("knowledge_retrieval")
        if (
            prediction_task is None
            or prediction_task.status != "completed"
            or knowledge_task is None
            or knowledge_task.status != "completed"
        ):
            return StepOutcome("skipped", {"reason": "analysis_context_unavailable"})
        prediction_context = _load_prediction_context(
            db,
            run,
            request,
            tasks,
        )
        chunks = _load_retrieved_chunks(db, run, tasks)
        try:
            analysis = analyze_purchase_request(
                db,
                run.tenant_id,
                request.id,
                provider=provider or create_provider(),
                prediction_context=prediction_context,
                retrieved_chunks=chunks,
                workflow_run_id=run.id,
            )
        except (LLMProviderError, AnalysisUnavailable) as error:
            raise WorkflowStepFailure("analysis_unavailable") from error
        return StepOutcome(
            "completed",
            {
                "analysis_id": str(analysis.id),
                "prompt_version": analysis.prompt_version,
                "provider": analysis.provider_name,
                "model": analysis.model_name,
            },
        )

    if step_key == "decision_handoff":
        failed_steps = [
            task.task_type
            for task in tasks.values()
            if task.status == "failed"
        ]
        return StepOutcome(
            "completed",
            {
                "handoff": "module_8_decision_engine",
                "decision_authority": "module_8_only",
                "failed_steps": failed_steps,
            },
        )

    raise WorkflowStepFailure("unknown_workflow_step", terminal=True)


def _finish_step(
    db: Session,
    tenant_id: UUID,
    run_id: UUID,
    step_key: str,
    outcome: StepOutcome,
    actor_user_id: UUID | None,
    correlation_id: UUID,
    execution_token: UUID,
) -> bool:
    run = db.scalar(
        select(WorkflowRun)
        .where(
            WorkflowRun.tenant_id == tenant_id,
            WorkflowRun.id == run_id,
        )
        .with_for_update()
    )
    if run is None:
        raise WorkflowNotFound("Workflow run not found")
    task = db.scalar(
        select(AgentTask).where(
            AgentTask.tenant_id == tenant_id,
            AgentTask.workflow_run_id == run_id,
            AgentTask.task_type == step_key,
        )
    )
    if (
        task is None
        or task.status != "running"
        or run.execution_token != execution_token
        or task.execution_token != execution_token
    ):
        db.rollback()
        return False
    task.status = outcome.status
    task.output = outcome.output
    task.finished_at = _utcnow()
    task.failure_reason = None
    _event(
        db,
        run,
        "task_skipped" if outcome.status == "skipped" else "task_completed",
        actor_user_id=actor_user_id,
        step_key=step_key,
        correlation_id=correlation_id,
        event_data={"result": outcome.status},
    )
    db.commit()
    return True


def _fail_step(
    db: Session,
    tenant_id: UUID,
    run_id: UUID,
    step_key: str,
    failure_code: str,
    actor_user_id: UUID | None,
    correlation_id: UUID,
    execution_token: UUID,
    *,
    terminal: bool = False,
) -> bool:
    run = db.scalar(
        select(WorkflowRun)
        .where(
            WorkflowRun.tenant_id == tenant_id,
            WorkflowRun.id == run_id,
        )
        .with_for_update()
    )
    if run is None:
        raise WorkflowNotFound("Workflow run not found")
    task = db.scalar(
        select(AgentTask).where(
            AgentTask.tenant_id == tenant_id,
            AgentTask.workflow_run_id == run_id,
            AgentTask.task_type == step_key,
        )
    )
    if (
        task is None
        or run.execution_token != execution_token
        or (
            task.status == "running"
            and task.execution_token != execution_token
        )
    ):
        db.rollback()
        return False
    task.status = "failed"
    task.failure_reason = failure_code
    task.finished_at = _utcnow()
    task.execution_token = None
    previous_status = run.status
    _transition(run, "failed" if terminal else "review_required")
    run.failure_reason = failure_code
    run.current_step = step_key
    run.finished_at = _utcnow()
    run.execution_token = None
    _event(
        db,
        run,
        "task_failed",
        actor_user_id=actor_user_id,
        from_state=previous_status,
        to_state=run.status,
        step_key=step_key,
        correlation_id=correlation_id,
        event_data={"failure_code": failure_code},
    )
    _audit(
        db,
        run,
        actor_user_id,
        "workflow_step_failed",
        {"step": step_key, "failure_code": failure_code},
    )
    db.commit()
    return True


def execute_purchase_workflow(
    db: Session,
    tenant_id: UUID,
    run_id: UUID,
    *,
    actor_user_id: UUID | None = None,
    provider=None,
) -> WorkflowRun:
    if actor_user_id is None:
        raise WorkflowForbidden("An authenticated actor is required")
    _, actor_roles = _verify_active_actor(db, tenant_id, actor_user_id)
    correlation_id = uuid4()
    run = db.scalar(
        select(WorkflowRun)
        .where(
            WorkflowRun.tenant_id == tenant_id,
            WorkflowRun.id == run_id,
        )
        .with_for_update()
    )
    if run is None:
        raise WorkflowNotFound("Workflow run not found")
    if run.created_by != actor_user_id and "admin" not in actor_roles:
        raise WorkflowForbidden("Only the run creator or tenant admin may execute")
    if run.status in {"ready_for_decision", "cancelled"}:
        return run
    if run.status == "running":
        return run
    if run.status not in {"queued", "review_required", "failed"}:
        raise WorkflowConflict("Workflow run cannot be executed from its current state")
    old_status = _transition(run, "running")
    execution_token = uuid4()
    run.execution_token = execution_token
    run.started_at = run.started_at or _utcnow()
    run.finished_at = None
    run.failure_reason = None
    _event(
        db,
        run,
        "workflow_execution_started",
        actor_user_id=actor_user_id,
        from_state=old_status,
        to_state="running",
        correlation_id=correlation_id,
    )
    db.commit()

    for step_key in STEP_ORDER:
        run = db.scalar(
            select(WorkflowRun)
            .where(
                WorkflowRun.tenant_id == tenant_id,
                WorkflowRun.id == run_id,
            )
            .with_for_update()
        )
        if run is None:
            raise WorkflowNotFound("Workflow run not found")
        if run.status != "running" or run.execution_token != execution_token:
            return run
        tasks = _task_map(db, run)
        task = tasks.get(step_key)
        if task is not None and task.status in {"completed", "skipped"}:
            continue
        if task is not None and task.status == "running":
            return run
        if task is not None and task.status == "failed":
            if (
                (
                    step_key not in RETRYABLE_STEPS
                    and task.failure_reason != "execution_interrupted"
                )
                or task.attempt_count >= MAX_STEP_ATTEMPTS
            ):
                _fail_step(
                    db,
                    tenant_id,
                    run_id,
                    step_key,
                    task.failure_reason or "step_attempts_exhausted",
                    actor_user_id,
                    correlation_id,
                    execution_token,
                    terminal=step_key == "request_validation",
                )
                return db.scalar(
                    select(WorkflowRun).where(
                        WorkflowRun.tenant_id == tenant_id,
                        WorkflowRun.id == run_id,
                    )
                )

        run = db.scalar(
            select(WorkflowRun)
            .where(
                WorkflowRun.tenant_id == tenant_id,
                WorkflowRun.id == run_id,
            )
            .with_for_update()
        )
        if run is None:
            raise WorkflowNotFound("Workflow run not found")
        task = db.scalar(
            select(AgentTask).where(
                AgentTask.tenant_id == tenant_id,
                AgentTask.workflow_run_id == run_id,
                AgentTask.task_type == step_key,
            )
        )
        if task is None:
            task = AgentTask(
                tenant_id=tenant_id,
                workflow_run_id=run_id,
                task_type=step_key,
                status="queued",
                output={},
                attempt_count=0,
                execution_token=execution_token,
            )
            db.add(task)
            db.flush()
        if task.attempt_count >= MAX_STEP_ATTEMPTS:
            _fail_step(
                db,
                tenant_id,
                run_id,
                step_key,
                "step_attempts_exhausted",
                actor_user_id,
                correlation_id,
                execution_token,
                terminal=step_key == "request_validation",
            )
            return db.scalar(
                select(WorkflowRun).where(
                    WorkflowRun.tenant_id == tenant_id,
                    WorkflowRun.id == run_id,
                )
            )
        task.status = "running"
        task.attempt_count += 1
        task.execution_token = execution_token
        task.started_at = _utcnow()
        task.finished_at = None
        task.failure_reason = None
        run.current_step = step_key
        _event(
            db,
            run,
            "task_started",
            actor_user_id=actor_user_id,
            step_key=step_key,
            correlation_id=correlation_id,
            event_data={"attempt": task.attempt_count},
        )
        db.commit()

        try:
            outcome = _perform_step(db, run, step_key, provider)
        except WorkflowStepFailure as error:
            failed = _fail_step(
                db,
                tenant_id,
                run_id,
                step_key,
                error.code,
                actor_user_id,
                correlation_id,
                execution_token,
                terminal=error.terminal,
            )
            if not failed:
                return get_workflow(db, tenant_id, run_id)
            return db.scalar(
                select(WorkflowRun).where(
                    WorkflowRun.tenant_id == tenant_id,
                    WorkflowRun.id == run_id,
                )
            )
        except Exception as error:
            db.rollback()
            logger.error(
                "workflow_step_execution_failed",
                extra={"step": step_key, "exception_type": type(error).__name__},
            )
            failed = _fail_step(
                db,
                tenant_id,
                run_id,
                step_key,
                "unexpected_step_failure",
                actor_user_id,
                correlation_id,
                execution_token,
            )
            if not failed:
                return get_workflow(db, tenant_id, run_id)
            raise WorkflowExecutionFailure(
                "Workflow execution failed; inspect the tenant-scoped workflow record"
            ) from error

        finished = _finish_step(
            db,
            tenant_id,
            run_id,
            step_key,
            outcome,
            actor_user_id,
            correlation_id,
            execution_token,
        )
        if not finished:
            return get_workflow(db, tenant_id, run_id)

    run = db.scalar(
        select(WorkflowRun)
        .where(
            WorkflowRun.tenant_id == tenant_id,
            WorkflowRun.id == run_id,
        )
        .with_for_update()
    )
    if run is None:
        raise WorkflowNotFound("Workflow run not found")
    if run.execution_token != execution_token:
        db.rollback()
        return run
    previous_status = _transition(run, "ready_for_decision")
    run.execution_token = None
    run.current_step = None
    run.finished_at = _utcnow()
    _event(
        db,
        run,
        "module_8_handoff_ready",
        actor_user_id=actor_user_id,
        from_state=previous_status,
        to_state=run.status,
        step_key="decision_handoff",
        correlation_id=correlation_id,
        event_data={"decision_authority": "module_8_only"},
    )
    _audit(
        db,
        run,
        actor_user_id,
        "module_8_handoff_ready",
        {"workflow_version": WORKFLOW_VERSION},
    )
    db.commit()
    return run


def start_purchase_workflow(
    db: Session,
    tenant_id: UUID,
    request_id: UUID,
    actor_user_id: UUID,
    *,
    is_admin: bool = False,
    provider=None,
) -> tuple[WorkflowRun, bool]:
    run, created = create_purchase_workflow(
        db,
        tenant_id,
        request_id,
        actor_user_id,
        is_admin=is_admin,
    )
    if created:
        run = execute_purchase_workflow(
            db,
            tenant_id,
            run.id,
            actor_user_id=actor_user_id,
            provider=provider,
        )
    return run, created


def retry_purchase_workflow(
    db: Session,
    tenant_id: UUID,
    run_id: UUID,
    actor_user_id: UUID,
    *,
    provider=None,
) -> WorkflowRun:
    _, actor_roles = _verify_active_actor(db, tenant_id, actor_user_id)
    run = db.scalar(
        select(WorkflowRun)
        .where(
            WorkflowRun.tenant_id == tenant_id,
            WorkflowRun.id == run_id,
        )
        .with_for_update()
    )
    if run is None:
        raise WorkflowNotFound("Workflow run not found")
    if run.created_by != actor_user_id and "admin" not in actor_roles:
        raise WorkflowForbidden("Only the run creator or tenant admin may retry")
    if run.status not in {"review_required", "failed"}:
        raise WorkflowConflict("Only failed or review-required workflows can be retried")
    failed_task = db.scalar(
        select(AgentTask).where(
            AgentTask.tenant_id == tenant_id,
            AgentTask.workflow_run_id == run.id,
            AgentTask.status == "failed",
        )
    )
    if failed_task is None or failed_task.task_type not in RETRYABLE_STEPS:
        raise WorkflowConflict("Workflow has no retryable failed task")
    if failed_task.attempt_count >= MAX_STEP_ATTEMPTS:
        raise WorkflowConflict("Workflow task retry limit has been reached")
    correlation_id = uuid4()
    previous_status = run.status
    _event(
        db,
        run,
        "workflow_retry_requested",
        actor_user_id=actor_user_id,
        from_state=previous_status,
        step_key=failed_task.task_type,
        correlation_id=correlation_id,
        event_data={"attempt": failed_task.attempt_count + 1},
    )
    _audit(
        db,
        run,
        actor_user_id,
        "workflow_retry_requested",
        {"step": failed_task.task_type},
    )
    db.commit()
    return execute_purchase_workflow(
        db,
        tenant_id,
        run.id,
        actor_user_id=actor_user_id,
        provider=provider,
    )


def cancel_purchase_workflow(
    db: Session,
    tenant_id: UUID,
    run_id: UUID,
    actor_user_id: UUID,
) -> WorkflowRun:
    _, actor_roles = _verify_active_actor(db, tenant_id, actor_user_id)
    run = db.scalar(
        select(WorkflowRun)
        .where(
            WorkflowRun.tenant_id == tenant_id,
            WorkflowRun.id == run_id,
        )
        .with_for_update()
    )
    if run is None:
        raise WorkflowNotFound("Workflow run not found")
    if run.created_by != actor_user_id and "admin" not in actor_roles:
        raise WorkflowForbidden("Only the run creator or tenant admin may cancel")
    active_task = db.scalar(
        select(AgentTask.id).where(
            AgentTask.tenant_id == tenant_id,
            AgentTask.workflow_run_id == run.id,
            AgentTask.status == "running",
        )
    )
    if (
        run.status not in {"queued", "failed", "review_required"}
        or active_task is not None
    ):
        raise WorkflowConflict(
            "Workflow can only be cancelled before handoff and between task executions"
        )
    previous_status = _transition(run, "cancelled")
    run.current_step = None
    run.finished_at = _utcnow()
    _event(
        db,
        run,
        "workflow_cancelled",
        actor_user_id=actor_user_id,
        from_state=previous_status,
        to_state="cancelled",
        correlation_id=uuid4(),
    )
    _audit(db, run, actor_user_id, "workflow_cancelled")
    db.commit()
    return run


def get_workflow(
    db: Session,
    tenant_id: UUID,
    run_id: UUID,
) -> WorkflowRun | None:
    return db.scalar(
        select(WorkflowRun).where(
            WorkflowRun.tenant_id == tenant_id,
            WorkflowRun.id == run_id,
        )
    )


def list_workflows(
    db: Session,
    tenant_id: UUID,
    limit: int = 50,
) -> list[WorkflowRun]:
    return list(
        db.scalars(
            select(WorkflowRun)
            .where(WorkflowRun.tenant_id == tenant_id)
            .order_by(WorkflowRun.started_at.desc(), WorkflowRun.id)
            .limit(limit)
        ).all()
    )


def list_workflow_events(
    db: Session,
    tenant_id: UUID,
    run_id: UUID,
) -> list[WorkflowEvent]:
    if get_workflow(db, tenant_id, run_id) is None:
        raise WorkflowNotFound("Workflow run not found")
    return list(
        db.scalars(
            select(WorkflowEvent)
            .where(
                WorkflowEvent.tenant_id == tenant_id,
                WorkflowEvent.workflow_run_id == run_id,
            )
            .order_by(WorkflowEvent.event_sequence)
        ).all()
    )


def list_workflow_tasks(
    db: Session,
    tenant_id: UUID,
    run_id: UUID,
) -> list[AgentTask]:
    if get_workflow(db, tenant_id, run_id) is None:
        raise WorkflowNotFound("Workflow run not found")
    return list(
        db.scalars(
            select(AgentTask)
            .where(
                AgentTask.tenant_id == tenant_id,
                AgentTask.workflow_run_id == run_id,
            )
            .order_by(AgentTask.id)
        ).all()
    )
