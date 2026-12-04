from __future__ import annotations

import hashlib
import logging
import os
import time
from typing import Any

import httpx
from fastapi import HTTPException, Request

from database import get_connection

logger = logging.getLogger("fitcoach.rate_limit")

# Endpoint category policies: (max_requests, window_seconds, message_label)
RATE_LIMIT_POLICIES: dict[str, tuple[int, int, str]] = {
    "auth_login": (10, 300, "login attempts"),
    "auth_register": (5, 900, "registration attempts"),
    "ai_chat": (20, 300, "AI Coach messages"),
    "ai_generate": (10, 600, "AI plan generation requests"),
}


def is_rate_limiting_enabled() -> bool:
    raw = (os.environ.get("RATE_LIMIT_ENABLED") or "true").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def _get_client_ip(request: Request | None) -> str:
    if request is None:
        return "unknown"
    forwarded = request.headers.get("x-forwarded-for") or ""
    if forwarded:
        first = forwarded.split(",")[0].strip()
        if first:
            return first
    real_ip = (request.headers.get("x-real-ip") or "").strip()
    if real_ip:
        return real_ip
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _hash_bucket(scope: str, identifier: str) -> str:
    """Hash client/user identifier so rate-limit rows never contain raw emails or IPs."""
    digest = hashlib.sha256(f"{scope}:{identifier}".encode("utf-8")).hexdigest()[:32]
    return f"{scope}:{digest}"


def _check_upstash_redis(bucket_key: str, max_requests: int, window_seconds: int) -> tuple[bool, int] | None:
    """Optional Upstash Redis REST sliding/fixed-window check when explicitly configured."""
    url = (os.environ.get("UPSTASH_REDIS_REST_URL") or "").strip().rstrip("/")
    token = (os.environ.get("UPSTASH_REDIS_REST_TOKEN") or "").strip()
    if not url or not token:
        return None

    headers = {"Authorization": f"Bearer {token}"}
    try:
        with httpx.Client(timeout=2.0) as client:
            incr_res = client.post(f"{url}/incr/{bucket_key}", headers=headers)
            if incr_res.status_code != 200:
                return None
            count = int((incr_res.json() or {}).get("result") or 0)
            if count == 1:
                client.post(f"{url}/expire/{bucket_key}/{window_seconds}", headers=headers)
                ttl = window_seconds
            else:
                ttl_res = client.post(f"{url}/ttl/{bucket_key}", headers=headers)
                ttl_raw = int((ttl_res.json() or {}).get("result") or window_seconds) if ttl_res.status_code == 200 else window_seconds
                ttl = ttl_raw if ttl_raw > 0 else window_seconds
            return (count <= max_requests), ttl
    except Exception as exc:
        logger.warning("Redis rate limiter unavailable (%s); falling back to shared DB store", type(exc).__name__)
        return None


def _check_db_rate_limit(bucket_key: str, max_requests: int, window_seconds: int, now_ts: int) -> tuple[bool, int]:
    """
    Shared database rate limiter (PostgreSQL in Vercel production, SQLite in local dev).
    Fails open only if the rate-limit storage itself raises unexpectedly so DB outages
    still surface standard 503 behavior on business queries.
    """
    conn = None
    try:
        conn = get_connection()
        with conn:
            # Opportunistically clean up stale expired windows (older than 1 hour)
            conn.execute(
                "DELETE FROM rate_limits WHERE window_start < ?",
                (now_ts - max(3600, window_seconds * 2),),
            )
            conn.execute(
                """
                INSERT INTO rate_limits (bucket_key, window_start, request_count, updated_at)
                VALUES (?, ?, 1, CURRENT_TIMESTAMP)
                ON CONFLICT (bucket_key) DO UPDATE SET
                    window_start = CASE
                        WHEN rate_limits.window_start + ? <= ? THEN excluded.window_start
                        ELSE rate_limits.window_start
                    END,
                    request_count = CASE
                        WHEN rate_limits.window_start + ? <= ? THEN 1
                        ELSE rate_limits.request_count + 1
                    END,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (bucket_key, now_ts, window_seconds, now_ts, window_seconds, now_ts),
            )
            row = conn.execute(
                "SELECT window_start, request_count FROM rate_limits WHERE bucket_key = ?",
                (bucket_key,),
            ).fetchone()
        if not row:
            return True, 0
        count = int(row["request_count"])
        win_start = int(row["window_start"])
        retry_after = max(1, (win_start + window_seconds) - now_ts)
        return (count <= max_requests), retry_after
    except Exception as exc:
        logger.warning("Shared DB rate limiter skipped (%s)", type(exc).__name__)
        return True, 0
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def enforce_rate_limit(
    request: Request | None,
    scope: str,
    *,
    subject_id: str | None = None,
    max_requests_override: int | None = None,
    window_seconds_override: int | None = None,
) -> dict[str, Any]:
    """
    Enforce endpoint-category rate limits using Upstash Redis (if configured) or shared SQL store.
    Raises HTTP 429 with Retry-After header when limit is exceeded.
    """
    if not is_rate_limiting_enabled():
        return {"allowed": True, "bypassed": True}

    policy = RATE_LIMIT_POLICIES.get(scope, (30, 300, "requests"))
    max_requests = max_requests_override if max_requests_override is not None else policy[0]
    window_seconds = window_seconds_override if window_seconds_override is not None else policy[1]
    label = policy[2]

    identifier = f"user:{subject_id}" if subject_id else f"ip:{_get_client_ip(request)}"
    bucket_key = _hash_bucket(scope, identifier)
    now_ts = int(time.time())

    redis_result = _check_upstash_redis(bucket_key, max_requests, window_seconds)
    if redis_result is not None:
        allowed, retry_after = redis_result
    else:
        allowed, retry_after = _check_db_rate_limit(bucket_key, max_requests, window_seconds, now_ts)

    if not allowed:
        logger.warning("Rate limit exceeded for category=%s retry_after=%ss", scope, retry_after)
        raise HTTPException(
            status_code=429,
            detail=f"Too many {label}. Please wait {retry_after} seconds and try again.",
            headers={"Retry-After": str(retry_after)},
        )

    return {"allowed": True, "scope": scope}
