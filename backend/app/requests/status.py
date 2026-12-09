from backend.app.models import RequestStatus


ALLOWED_REQUEST_STATUS_TRANSITIONS = {
    RequestStatus.SUBMITTED: frozenset(
        {
            RequestStatus.IN_REVIEW,
            RequestStatus.CANCELLED,
        }
    ),
    RequestStatus.IN_REVIEW: frozenset(
        {
            RequestStatus.APPROVED,
            RequestStatus.REJECTED,
            RequestStatus.CANCELLED,
        }
    ),
    RequestStatus.APPROVED: frozenset(
        {
            RequestStatus.COMPLETED,
            RequestStatus.CANCELLED,
        }
    ),
    RequestStatus.REJECTED: frozenset(),
    RequestStatus.CANCELLED: frozenset(),
    RequestStatus.COMPLETED: frozenset(),
}


class InvalidRequestStatusTransition(ValueError):
    pass


def ensure_allowed_request_status_transition(
    current_status: str,
    next_status: RequestStatus,
) -> None:
    try:
        current = RequestStatus(current_status)
    except ValueError as error:
        raise InvalidRequestStatusTransition(
            f"Unknown current request status: {current_status}"
        ) from error

    if next_status not in ALLOWED_REQUEST_STATUS_TRANSITIONS[current]:
        raise InvalidRequestStatusTransition(
            f"Cannot transition request from {current.value} "
            f"to {next_status.value}"
        )
