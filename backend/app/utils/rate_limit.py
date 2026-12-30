"""
In-memory rate limiter (per-user, per-endpoint).
For production scale, switch to Redis.
"""
from collections import defaultdict
from time import time
from fastapi import HTTPException, status

# Structure: {"endpoint:user_id": [timestamp1, timestamp2, ...]}
_request_log = defaultdict(list)


def check_rate_limit(
    user_id: str,
    max_requests: int = 15,
    window_seconds: int = 60,
    endpoint: str = "process",
):
    """
    Check if user has exceeded rate limit.
    Raises HTTPException 429 if exceeded.

    max_requests: max allowed in window
    window_seconds: time window in seconds
    endpoint: identifier for the endpoint (for separate limits)
    """
    if not user_id:
        return

    key = f"{endpoint}:{user_id}"
    now = time()
    cutoff = now - window_seconds

    # Remove old timestamps outside window
    _request_log[key] = [t for t in _request_log[key] if t > cutoff]

    # Check limit
    if len(_request_log[key]) >= max_requests:
        retry_after = max(1, int(window_seconds - (now - _request_log[key][0])))
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                f"Rate limit exceeded: max {max_requests} requests per {window_seconds}s. "
                f"Please try again in {retry_after} seconds."
            ),
            headers={"Retry-After": str(retry_after)},
        )

    # Record this request
    _request_log[key].append(now)
