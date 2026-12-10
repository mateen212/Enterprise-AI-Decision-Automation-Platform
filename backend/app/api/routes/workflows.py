from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from backend.app.db.session import get_db
from backend.app.identity.dependencies import (
    get_current_tenant_id,
    get_current_user,
)
from backend.app.identity.authorization import get_accessible_request
from backend.app.identity.service import get_user_roles
from backend.app.models import AgentTask, User, WorkflowEvent, WorkflowRun
from backend.app.workflows.service import (
    WorkflowConflict,
    WorkflowExecutionFailure,
    WorkflowForbidden,
    WorkflowNotFound,
    cancel_purchase_workflow,
    get_workflow,
    list_workflow_events,
    list_workflow_tasks,
    list_workflows,
    retry_purchase_workflow,
    start_purchase_workflow,
)


router = APIRouter(prefix="/api/v1/workflows", tags=["Workflows"])


def _workflow_response(run: WorkflowRun) -> dict:
    return {
        "id": run.id,
        "tenant_id": run.tenant_id,
        "request_id": run.request_id,
        "workflow_type": run.workflow_type,
        "workflow_definition_id": run.workflow_definition_id,
        "workflow_version": (run.metadata_json or {}).get("workflow_version"),
        "status": run.status,
        "current_step": run.current_step,
        "failure_reason": run.failure_reason,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
    }


def _event_response(event: WorkflowEvent) -> dict:
    return {
        "id": event.id,
        "sequence": event.event_sequence,
        "actor_user_id": event.actor_user_id,
        "event_type": event.event_type,
        "from_state": event.from_state,
        "to_state": event.to_state,
        "step": event.step_key,
        "correlation_id": event.correlation_id,
        "data": event.event_data,
        "created_at": event.created_at,
    }


def _task_response(task: AgentTask) -> dict:
    return {
        "id": task.id,
        "task_type": task.task_type,
        "status": task.status,
        "attempt_count": task.attempt_count,
        "output": task.output,
        "failure_reason": task.failure_reason,
        "started_at": task.started_at,
        "finished_at": task.finished_at,
    }


def _is_admin(db: Session, user: User) -> bool:
    return "admin" in get_user_roles(db, user.id, user.tenant_id)


def _can_manage(db: Session, run: WorkflowRun, user: User) -> bool:
    return run.created_by == user.id or _is_admin(db, user)


def _get_manageable_workflow(
    db: Session,
    tenant_id: UUID,
    workflow_id: UUID,
    current_user: User,
) -> WorkflowRun:
    run = get_workflow(db, tenant_id, workflow_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Workflow run not found")
    if not _can_manage(db, run, current_user):
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    return run


@router.post(
    "/purchase-requests/{request_id}",
    status_code=status.HTTP_201_CREATED,
)
def start_workflow(
    request_id: UUID,
    response: Response,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    try:
        run, created = start_purchase_workflow(
            db,
            tenant_id,
            request_id,
            current_user.id,
            is_admin=_is_admin(db, current_user),
        )
    except WorkflowNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except WorkflowForbidden as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except WorkflowConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except WorkflowExecutionFailure as error:
        raise HTTPException(
            status_code=503,
            detail="Workflow execution failed; inspect workflow status",
        ) from error
    if not created:
        response.status_code = status.HTTP_200_OK
    return _workflow_response(run)


@router.get("")
def get_workflows(
    limit: int = 50,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    if not 1 <= limit <= 100:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 100")
    rows = list_workflows(db, tenant_id, limit)
    roles = set(get_user_roles(db, current_user.id, tenant_id))
    if roles.intersection({"admin", "approver", "decision_evaluator"}):
        return [_workflow_response(run) for run in rows]
    return [
        _workflow_response(run)
        for run in rows
        if get_accessible_request(db, tenant_id, run.request_id, current_user)
    ]


@router.get("/{workflow_id}")
def get_workflow_status(
    workflow_id: UUID,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    run = get_workflow(db, tenant_id, workflow_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Workflow run not found")
    if get_accessible_request(db, tenant_id, run.request_id, current_user) is None:
        raise HTTPException(status_code=404, detail="Workflow run not found")
    return _workflow_response(run)


@router.get("/{workflow_id}/events")
def get_workflow_events(
    workflow_id: UUID,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    run = get_workflow(db, tenant_id, workflow_id)
    if run is None or get_accessible_request(
        db, tenant_id, run.request_id, current_user
    ) is None:
        raise HTTPException(status_code=404, detail="Workflow run not found")
    try:
        events = list_workflow_events(db, tenant_id, workflow_id)
    except WorkflowNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return [_event_response(event) for event in events]


@router.get("/{workflow_id}/tasks")
def get_workflow_tasks(
    workflow_id: UUID,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    run = get_workflow(db, tenant_id, workflow_id)
    if run is None or get_accessible_request(
        db, tenant_id, run.request_id, current_user
    ) is None:
        raise HTTPException(status_code=404, detail="Workflow run not found")
    try:
        tasks = list_workflow_tasks(db, tenant_id, workflow_id)
    except WorkflowNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return [_task_response(task) for task in tasks]


@router.post("/{workflow_id}/retry")
def retry_workflow(
    workflow_id: UUID,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    _get_manageable_workflow(db, tenant_id, workflow_id, current_user)
    try:
        run = retry_purchase_workflow(
            db,
            tenant_id,
            workflow_id,
            current_user.id,
        )
    except WorkflowNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except WorkflowConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except WorkflowExecutionFailure as error:
        raise HTTPException(
            status_code=503,
            detail="Workflow execution failed; inspect workflow status",
        ) from error
    return _workflow_response(run)


@router.post("/{workflow_id}/cancel")
def cancel_workflow(
    workflow_id: UUID,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    _get_manageable_workflow(db, tenant_id, workflow_id, current_user)
    try:
        run = cancel_purchase_workflow(
            db,
            tenant_id,
            workflow_id,
            current_user.id,
        )
    except WorkflowNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except WorkflowConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return _workflow_response(run)
