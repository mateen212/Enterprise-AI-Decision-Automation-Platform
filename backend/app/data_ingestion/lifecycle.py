VALID_IMPORT_TRANSITIONS = {
    "pending": {"extracting", "cancelled", "failed"},
    "extracting": {"validating", "cancelled", "failed"},
    "validating": {"transforming", "cancelled", "failed"},
    "transforming": {"loading", "cancelled", "failed"},
    "loading": {"completed", "completed_with_errors", "cancelled", "failed"},
}


class InvalidImportTransition(ValueError):
    pass


def transition_import(job, next_status: str) -> None:
    allowed = VALID_IMPORT_TRANSITIONS.get(job.status, set())
    if next_status not in allowed:
        raise InvalidImportTransition(
            f"Cannot transition import from {job.status} to {next_status}"
        )
    job.status = next_status
