import os
import tempfile
import uuid

from sqlalchemy.exc import IntegrityError

from backend.app.data_ingestion.csv_etl import (
    count_duplicate_rows,
    count_rejected_rows,
    extract_csv,
    transform_and_validate,
)
from backend.app.integrations.postgres_connector import extract_postgres_table
from backend.app.data_ingestion.lifecycle import transition_import
from backend.app.models import (
    AuditLog,
    BusinessRequest,
    ImportError,
    ImportJob,
    Integration,
)
from backend.app.models.entities import (
    BUSINESS_REQUEST_IDENTITY_INDEX,
    utcnow,
)


def _is_identity_uniqueness_conflict(error):
    original = error.orig
    diagnostic = getattr(original, "diag", None)
    if getattr(diagnostic, "constraint_name", None) == (
        BUSINESS_REQUEST_IDENTITY_INDEX
    ):
        return True

    return str(original).lower() == (
        "unique constraint failed: business_requests.tenant_id, "
        "business_requests.request_type, "
        "business_requests.import_identity_key"
    )


def _record_failed_import(db, job, error):
    db.rollback()
    job.total_rows = 0
    job.valid_rows = 0
    job.inserted_rows = 0
    job.skipped_rows = 0
    job.rejected_rows = 0
    job.status = "failed"
    job.completed_at = utcnow()
    job.error_summary = {
        "total_errors": 1,
        "message": str(error),
    }
    db.add(job)
    try:
        db.commit()
        db.refresh(job)
    except Exception as persistence_error:
        db.rollback()
        raise RuntimeError(
            "The import failed and its failure status could not be persisted"
        ) from persistence_error
    return job


def job_report(job):
    return {
        "id": job.id,
        "retry_of_id": job.retry_of_id,
        "tenant_id": job.tenant_id,
        "source_type": job.source_type,
        "source_name": job.source_name,
        "status": job.status,
        "total_rows": job.total_rows,
        "valid_rows": job.valid_rows,
        "inserted_rows": job.inserted_rows,
        "skipped_rows": job.skipped_rows,
        "duplicate_rows": job.skipped_rows,
        "rejected_rows": job.rejected_rows,
        "started_at": job.started_at,
        "completed_at": job.completed_at,
        "error_summary": job.error_summary,
    }


def preview_csv(content, max_rows, mapping, request_type):
    headers, rows = extract_csv(content, max_rows)
    valid, errors = transform_and_validate(
        headers,
        rows,
        mapping,
        request_type,
    )
    return {
        "headers": headers,
        "total_rows": len(rows),
        "valid_rows": len(valid) + count_duplicate_rows(errors),
        "duplicate_rows": count_duplicate_rows(errors),
        "rejected_rows": count_rejected_rows(errors),
        "preview": [item["payload"] for item in valid[:20]],
        "errors": errors[:100],
    }


def run_csv_import(
    db,
    tenant_id,
    user_id,
    filename,
    content,
    mapping,
    request_type,
    max_rows,
    retry_of_id=None,
):
    job = ImportJob(
        tenant_id=tenant_id,
        created_by=user_id,
        retry_of_id=retry_of_id,
        source_type="csv",
        source_name=filename,
        mapping=mapping,
        request_type=request_type,
        status="pending",
    )
    db.add(job)
    db.flush()

    try:
        transition_import(job, "extracting")
        with tempfile.TemporaryDirectory(prefix=f"tenant-{tenant_id}-") as temp_dir:
            temp_path = os.path.join(temp_dir, "upload.csv")
            with open(temp_path, "wb") as temp_file:
                temp_file.write(content)
            with open(temp_path, "rb") as temp_file:
                safe_content = temp_file.read()
            headers, rows = extract_csv(safe_content, max_rows)

        transition_import(job, "validating")
        valid, errors = transform_and_validate(
            headers,
            rows,
            mapping,
            request_type,
        )
        transition_import(job, "transforming")
        transition_import(job, "loading")

        job.total_rows = len(rows)
        job.valid_rows = len(valid) + count_duplicate_rows(errors)
        job.rejected_rows = count_rejected_rows(errors)

        inserted = 0
        skipped = count_duplicate_rows(errors)
        for item in valid:
            payload = dict(item["payload"])
            payload["_source"] = {
                "import_id": str(job.id),
                "row_number": item["row_number"],
                "filename": filename,
            }
            try:
                with db.begin_nested():
                    db.add(BusinessRequest(
                        tenant_id=tenant_id,
                        submitted_by=user_id,
                        request_type=request_type,
                        status="submitted",
                        payload=payload,
                        import_identity_key=item["identity_key"],
                    ))
                    db.flush()
                inserted += 1
            except IntegrityError as error:
                if not _is_identity_uniqueness_conflict(error):
                    raise
                skipped += 1

        for error in errors:
            db.add(ImportError(
                tenant_id=tenant_id,
                import_id=job.id,
                row_number=error["row_number"],
                field_name=error.get("field_name"),
                error_code=error["error_code"],
                explanation=error["explanation"],
                source_value=error.get("source_value"),
            ))

        job.inserted_rows = inserted
        job.skipped_rows = skipped
        job.rejected_rows = count_rejected_rows(errors)
        job.error_summary = {
            "total_errors": len(errors),
            "codes": sorted({
                error["error_code"] for error in errors
            }),
        }

        next_status = (
            "completed_with_errors"
            if errors
            else "completed"
        )
        transition_import(job, next_status)
        job.completed_at = utcnow()
        db.add(AuditLog(
            tenant_id=tenant_id,
            actor_user_id=user_id,
            entity_type="import_job",
            entity_id=job.id,
            action="completed",
            metadata_json={
                "status": job.status,
                "source_type": "csv",
                "inserted_rows": inserted,
                "rejected_rows": job.rejected_rows,
            },
            created_at=utcnow(),
        ))
        db.commit()
        db.refresh(job)
        return job
    except Exception as error:
        return _record_failed_import(db, job, error)


def run_database_import(
    db,
    tenant_id,
    user_id,
    integration,
    mapping,
    request_type,
    max_rows,
    approved_hosts,
    source_secret_prefix,
    source_secret_environment_variable,
    source_sslmode,
    source_sslrootcert,
    allow_private_hosts=None,
):
    job = ImportJob(
        tenant_id=tenant_id,
        created_by=user_id,
        integration_id=integration.id,
        source_type="postgresql",
        source_name=integration.name,
        mapping=mapping,
        request_type=request_type,
        status="pending",
        source_metadata={
            "provider": "postgresql",
            "table": integration.config.get("table"),
        },
    )
    db.add(job)
    db.flush()

    try:
        transition_import(job, "extracting")
        headers, rows = extract_postgres_table(
            integration.config,
            approved_hosts,
            secret_environment_variable=source_secret_environment_variable,
            source_secret_prefix=source_secret_prefix,
            max_rows=max_rows,
            allow_private_hosts=allow_private_hosts,
            sslmode=source_sslmode,
            sslrootcert=source_sslrootcert,
            columns=tuple(mapping),
        )
        transition_import(job, "validating")
        valid, errors = transform_and_validate(
            headers,
            rows,
            mapping,
            request_type,
        )
        transition_import(job, "transforming")
        transition_import(job, "loading")

        job.total_rows = len(rows)
        job.valid_rows = len(valid) + count_duplicate_rows(errors)
        inserted = 0
        skipped = count_duplicate_rows(errors)

        for item in valid:
            payload = dict(item["payload"])
            payload["_source"] = {
                "import_id": str(job.id),
                "row_number": item["row_number"],
                "integration_id": str(integration.id),
                "table": integration.config.get("table"),
            }
            try:
                with db.begin_nested():
                    db.add(BusinessRequest(
                        tenant_id=tenant_id,
                        submitted_by=user_id,
                        request_type=request_type,
                        status="submitted",
                        payload=payload,
                        import_identity_key=item["identity_key"],
                    ))
                    db.flush()
                inserted += 1
            except IntegrityError as error:
                if not _is_identity_uniqueness_conflict(error):
                    raise
                skipped += 1

        for error in errors:
            db.add(ImportError(
                tenant_id=tenant_id,
                import_id=job.id,
                row_number=error["row_number"],
                field_name=error.get("field_name"),
                error_code=error["error_code"],
                explanation=error["explanation"],
                source_value=error.get("source_value"),
            ))

        job.inserted_rows = inserted
        job.skipped_rows = skipped
        job.rejected_rows = count_rejected_rows(errors)
        job.error_summary = {
            "total_errors": len(errors),
            "codes": sorted({error["error_code"] for error in errors}),
        }
        transition_import(
            job,
            "completed_with_errors" if errors else "completed",
        )
        job.completed_at = utcnow()
        db.add(AuditLog(
            tenant_id=tenant_id,
            actor_user_id=user_id,
            entity_type="import_job",
            entity_id=job.id,
            action="completed",
            metadata_json={
                "status": job.status,
                "source_type": "postgresql",
                "inserted_rows": inserted,
                "rejected_rows": job.rejected_rows,
            },
            created_at=utcnow(),
        ))
        db.commit()
        db.refresh(job)
        return job
    except Exception as error:
        return _record_failed_import(db, job, error)
