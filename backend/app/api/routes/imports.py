import json
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    UploadFile,
    status,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.data_ingestion.service import (
    job_report,
    preview_csv,
    run_csv_import,
    run_database_import,
)
from backend.app.data_ingestion.lifecycle import transition_import
from backend.app.data_ingestion.csv_etl import canonical_request_type
from backend.app.db.session import get_db
from backend.app.identity.dependencies import get_current_tenant_id, require_roles
from backend.app.integrations.postgres_connector import (
    ConnectorConfigurationError,
    authorized_secret_environment_variable,
)
from backend.app.models import ImportError, ImportJob, User, Integration
from backend.app.models.entities import utcnow


router = APIRouter(prefix="/api/v1", tags=["Data Imports"])


def parse_mapping(mapping: str | None) -> dict:
    if not mapping:
        return {}
    try:
        value = json.loads(mapping)
    except json.JSONDecodeError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="mapping must be valid JSON",
        ) from error
    if not isinstance(value, dict):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="mapping must be a JSON object",
        )
    return value


@router.post("/imports/preview")
async def preview_import(
    file: UploadFile = File(...),
    request_type: str = Form(...),
    mapping: str | None = Form(default=None),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    settings = get_settings()
    try:
        request_type = canonical_request_type(request_type)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(error),
        ) from error
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Only CSV files are supported",
        )
    content = await file.read(settings.csv_upload_limit_bytes + 1)
    if len(content) > settings.csv_upload_limit_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="CSV file exceeds the configured upload-size limit",
        )
    try:
        return preview_csv(
            content,
            settings.csv_row_limit,
            parse_mapping(mapping),
            request_type,
        )
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(error),
        ) from error


@router.post("/imports", status_code=status.HTTP_201_CREATED)
async def create_import(
    file: UploadFile | None = File(default=None),
    request_type: str = Form(...),
    mapping: str | None = Form(default=None),
    integration_id: UUID | None = Form(default=None),
    current_user: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    settings = get_settings()
    try:
        request_type = canonical_request_type(request_type)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(error),
        ) from error

    if integration_id is not None:
        integration = db.scalar(
            select(Integration).where(
                Integration.tenant_id == tenant_id,
                Integration.id == integration_id,
            )
        )
        if integration is None:
            raise HTTPException(status_code=404, detail="Integration not found")
        try:
            secret_environment_variable = (
                authorized_secret_environment_variable(
                    tenant_id,
                    integration.secret_reference,
                    settings.source_secret_bindings,
                    settings.source_secret_prefix,
                )
            )
            job = run_database_import(
                db,
                tenant_id,
                current_user.id,
                integration,
                parse_mapping(mapping),
                request_type,
                settings.csv_row_limit,
                approved_hosts={
                    host.strip()
                    for host in settings.approved_database_hosts.split(",")
                    if host.strip()
                },
                source_secret_prefix=settings.source_secret_prefix,
                source_secret_environment_variable=secret_environment_variable,
                source_sslmode=settings.source_sslmode,
                source_sslrootcert=settings.source_sslrootcert,
                allow_private_hosts={
                    host.strip()
                    for host in settings.allow_private_database_hosts.split(",")
                    if host.strip()
                },
            )
        except ConnectorConfigurationError as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(error),
            ) from error
        return job_report(job)

    if file is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A CSV file or integration_id is required",
        )
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Only CSV files are supported",
        )
    content = await file.read(settings.csv_upload_limit_bytes + 1)
    if len(content) > settings.csv_upload_limit_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="CSV file exceeds the configured upload-size limit",
        )
    try:
        job = run_csv_import(
            db,
            tenant_id,
            current_user.id,
            file.filename,
            content,
            parse_mapping(mapping),
            request_type,
            settings.csv_row_limit,
        )
    except Exception as error:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Import could not be processed",
        ) from error

    return job_report(job)


@router.get("/imports")
def list_imports(
    _: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    jobs = db.scalars(
        select(ImportJob)
        .where(ImportJob.tenant_id == tenant_id)
        .order_by(ImportJob.created_at.desc())
        .limit(100)
    ).all()
    return [job_report(job) for job in jobs]


@router.get("/imports/{import_id}")
def get_import(
    import_id: UUID,
    _: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    job = db.scalar(
        select(ImportJob).where(
            ImportJob.tenant_id == tenant_id,
            ImportJob.id == import_id,
        )
    )
    if job is None:
        raise HTTPException(status_code=404, detail="Import not found")
    return job_report(job)


@router.get("/imports/{import_id}/errors")
def get_import_errors(
    import_id: UUID,
    _: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    job = db.scalar(
        select(ImportJob).where(
            ImportJob.tenant_id == tenant_id,
            ImportJob.id == import_id,
        )
    )
    if job is None:
        raise HTTPException(status_code=404, detail="Import not found")
    errors = db.scalars(
        select(ImportError)
        .where(
            ImportError.tenant_id == tenant_id,
            ImportError.import_id == import_id,
        )
        .order_by(ImportError.row_number)
    ).all()
    return {
        "import_id": import_id,
        "errors": [
            {
                "row_number": error.row_number,
                "field_name": error.field_name,
                "error_code": error.error_code,
                "explanation": error.explanation,
            }
            for error in errors
        ],
    }


@router.post("/imports/{import_id}/retry")
async def retry_import(
    import_id: UUID,
    file: UploadFile | None = File(default=None),
    request_type: str = Form(default=None),
    mapping: str | None = Form(default=None),
    current_user: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    job = db.scalar(
        select(ImportJob)
        .where(
            ImportJob.tenant_id == tenant_id,
            ImportJob.id == import_id,
        )
        .with_for_update()
    )
    if job is None:
        raise HTTPException(status_code=404, detail="Import not found")
    if job.status in {"completed", "completed_with_errors"}:
        return job_report(job)
    if job.status != "failed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Import cannot be retried from {job.status}",
        )
    if job.source_type != "csv":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Database-source retry must create a new import",
        )

    previous_attempt = db.scalar(
        select(ImportJob).where(
            ImportJob.tenant_id == tenant_id,
            ImportJob.retry_of_id == job.id,
        )
    )
    if previous_attempt is not None:
        return job_report(previous_attempt)

    if file is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Retry requires a replacement CSV upload",
        )
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Retry requires a replacement CSV upload",
        )
    settings = get_settings()
    content = await file.read(settings.csv_upload_limit_bytes + 1)
    if len(content) > settings.csv_upload_limit_bytes:
        raise HTTPException(
            status_code=413,
            detail="CSV file exceeds the configured upload-size limit",
        )
    try:
        retry_request_type = canonical_request_type(request_type or job.request_type)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(error),
        ) from error
    retry_mapping = parse_mapping(mapping) if mapping is not None else job.mapping
    new_job = run_csv_import(
        db,
        tenant_id,
        current_user.id,
        file.filename,
        content,
        retry_mapping,
        retry_request_type,
        settings.csv_row_limit,
        retry_of_id=job.id,
    )
    return job_report(new_job)


@router.post("/imports/{import_id}/cancel")
def cancel_import(
    import_id: UUID,
    current_user: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    job = db.scalar(
        select(ImportJob)
        .where(
            ImportJob.tenant_id == tenant_id,
            ImportJob.id == import_id,
        )
        .with_for_update()
    )
    if job is None:
        raise HTTPException(status_code=404, detail="Import not found")
    if job.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Only pending imports can be cancelled; synchronous imports "
                "cannot be interrupted while processing"
            ),
        )
    transition_import(job, "cancelled")
    job.completed_at = utcnow()
    db.commit()
    db.refresh(job)
    return job_report(job)
