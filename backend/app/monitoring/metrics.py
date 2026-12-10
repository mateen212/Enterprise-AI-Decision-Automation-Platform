from collections import Counter, defaultdict
from threading import Lock


_lock = Lock()
_requests: Counter[tuple[str, str]] = Counter()
_duration_sum: defaultdict[str, float] = defaultdict(float)
_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"}


def record_request(method: str, status_code: int, duration_seconds: float) -> None:
    method = method.upper()
    if method not in _METHODS:
        method = "OTHER"
    status_class = f"{status_code // 100}xx"
    with _lock:
        _requests[(method, status_class)] += 1
        _duration_sum[method] += duration_seconds


def render_metrics() -> str:
    with _lock:
        request_rows = sorted(_requests.items())
        duration_rows = sorted(_duration_sum.items())
    lines = [
        "# HELP platform_http_requests_total Requests served by method and status class.",
        "# TYPE platform_http_requests_total counter",
    ]
    lines.extend(
        f'platform_http_requests_total{{method="{method}",status_class="{status}"}} {count}'
        for (method, status), count in request_rows
    )
    lines.extend([
        "# HELP platform_http_request_duration_seconds_sum Cumulative request duration.",
        "# TYPE platform_http_request_duration_seconds_sum counter",
    ])
    lines.extend(
        f'platform_http_request_duration_seconds_sum{{method="{method}"}} {duration:.6f}'
        for method, duration in duration_rows
    )
    return "\n".join(lines) + "\n"
