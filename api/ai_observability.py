from __future__ import annotations

import logging
import threading
from typing import Any

logger = logging.getLogger("fitcoach.ai")

_METRICS_LOCK = threading.Lock()
_METRICS: dict[str, Any] = {
    "requests_total": 0,
    "successes_total": 0,
    "failures_total": 0,
    "fallbacks_total": 0,
    "validation_failures_total": 0,
    "error_categories": {
        "timeout": 0,
        "rate_limit": 0,
        "auth_failure": 0,
        "invalid_response": 0,
        "empty_response": 0,
        "invalid_json": 0,
        "server_error": 0,
        "network_failure": 0,
    },
    "by_request_type": {},
}


def record_ai_event(
    *,
    model: str,
    request_type: str,
    latency_ms: float,
    success: bool,
    fallback_used: bool = False,
    error_category: str | None = None,
    validation_failed: bool = False,
) -> None:
    """Record non-PII AI operational telemetry and emit a concise log line."""
    safe_latency = round(max(0.0, float(latency_ms)), 2)

    with _METRICS_LOCK:
        _METRICS["requests_total"] += 1
        if success:
            _METRICS["successes_total"] += 1
        else:
            _METRICS["failures_total"] += 1
        if fallback_used:
            _METRICS["fallbacks_total"] += 1
        if validation_failed:
            _METRICS["validation_failures_total"] += 1
        if error_category:
            cats = _METRICS["error_categories"]
            cats[error_category] = cats.get(error_category, 0) + 1

        bucket = _METRICS["by_request_type"].setdefault(
            request_type,
            {
                "requests": 0,
                "successes": 0,
                "failures": 0,
                "fallbacks": 0,
                "validation_failures": 0,
                "total_latency_ms": 0.0,
                "avg_latency_ms": 0.0,
                "model": model,
            },
        )
        bucket["model"] = model
        bucket["requests"] += 1
        bucket["total_latency_ms"] = round(bucket["total_latency_ms"] + safe_latency, 2)
        bucket["avg_latency_ms"] = round(bucket["total_latency_ms"] / bucket["requests"], 2)
        if success:
            bucket["successes"] += 1
        else:
            bucket["failures"] += 1
        if fallback_used:
            bucket["fallbacks"] += 1
        if validation_failed:
            bucket["validation_failures"] += 1

    if success and not fallback_used and not validation_failed:
        logger.info(
            "ai_request model=%s type=%s status=ok latency_ms=%.1f",
            model,
            request_type,
            safe_latency,
        )
    else:
        logger.warning(
            "ai_request model=%s type=%s status=%s error_category=%s fallback=%s validation_failed=%s latency_ms=%.1f",
            model,
            request_type,
            "ok" if success else "error",
            error_category or "none",
            fallback_used,
            validation_failed,
            safe_latency,
        )


def get_ai_metrics() -> dict[str, Any]:
    """Return a snapshot of AI observability counters without sensitive data."""
    with _METRICS_LOCK:
        return {
            "requests_total": _METRICS["requests_total"],
            "successes_total": _METRICS["successes_total"],
            "failures_total": _METRICS["failures_total"],
            "fallbacks_total": _METRICS["fallbacks_total"],
            "validation_failures_total": _METRICS["validation_failures_total"],
            "error_categories": dict(_METRICS["error_categories"]),
            "by_request_type": {k: dict(v) for k, v in _METRICS["by_request_type"].items()},
        }


def reset_ai_metrics() -> None:
    """Reset in-memory AI observability counters (for isolated tests)."""
    with _METRICS_LOCK:
        _METRICS["requests_total"] = 0
        _METRICS["successes_total"] = 0
        _METRICS["failures_total"] = 0
        _METRICS["fallbacks_total"] = 0
        _METRICS["validation_failures_total"] = 0
        for key in _METRICS["error_categories"]:
            _METRICS["error_categories"][key] = 0
        _METRICS["by_request_type"].clear()
