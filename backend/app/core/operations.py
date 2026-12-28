"""Bounded, per-process counters and privacy-safe operational events."""

import json
import logging
import time
from collections import Counter, deque
from threading import Lock

from .config import settings

log = logging.getLogger("uvicorn.error")
_started = time.monotonic()
_lock = Lock()
_counts = Counter()
_latency = deque(maxlen=256)


def record_request(request, status: int, elapsed: float) -> None:
    ms = round(elapsed * 1000, 1)
    with _lock:
        _counts["requests"] += 1
        _counts["server_errors"] += int(status >= 500)
        _counts["rate_limited"] += int(status == 429)
        _latency.append(ms)
    method = request.method
    log.log(
        logging.ERROR if status >= 500 else logging.INFO,
        json.dumps({
            "event": "http_response",
            "request_id": request.state.request_id,
            "method": method if method in {"GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"} else "other",
            "route": getattr(request.scope.get("route"), "path", "-"),
            "status": status,
            "headers_ms": ms,
        }),
    )


def alert(event: str) -> None:
    # Only call with constant identifiers. No user IDs, document names or error messages.
    with _lock:
        _counts[event] += 1
    log.warning(json.dumps({"event": event}))


def snapshot() -> dict:
    with _lock:
        times = sorted(_latency)
        counts = dict(_counts)
    return {
        "uptime_seconds": int(time.monotonic() - _started),
        "counters": counts,
        "sample_size": len(times),
        "p95_headers_ms": times[(95 * len(times) - 1) // 100] if times else None,
    }


def budget_warning(tokens: int, micros: int) -> bool:
    return (
        tokens * 5 >= settings.global_monthly_tokens * 4
        or micros * 5 >= settings.global_monthly_cents * 10_000 * 4
    )
