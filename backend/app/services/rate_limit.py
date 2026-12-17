"""Stateless-safe rate limiting backed by SQLite or Neon Postgres."""

from fastapi import HTTPException, Request, status

from app.config import Settings


def get_client_ip(request: Request, trust_proxy: bool = True) -> str:
    """Resolve client IP address safely with optional proxy header extraction."""
    if trust_proxy:
        xff = (request.headers.get("x-forwarded-for") or "").strip()
        if xff:
            first = xff.split(",")[0].strip()
            if first:
                return first[:64]
        xri = (request.headers.get("x-real-ip") or "").strip()
        if xri:
            return xri[:64]
    if request.client and request.client.host:
        return str(request.client.host)[:64]
    return "unknown"


async def enforce_rate_limit(
    request: Request,
    store: object,
    settings: Settings,
    scope: str,
    limit: int,
    user_id: str | None = None,
) -> None:
    """Throttle requests per IP and per user via persistent store; raises 429 + Retry-After."""
    window = max(1, int(settings.rate_limit_window_seconds))
    ip = get_client_ip(request, trust_proxy=settings.trust_proxy_headers)

    buckets = [f"rl:{scope}:ip:{ip}"]
    if user_id:
        buckets.append(f"rl:{scope}:usr:{user_id}")

    for bucket in buckets:
        allowed, retry_after = await store.check_rate_limit(bucket, limit, window)  # type: ignore[attr-defined]
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded. Please wait before trying again.",
                headers={"Retry-After": str(max(1, retry_after))},
            )
