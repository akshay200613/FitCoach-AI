from __future__ import annotations

import datetime
import importlib
import sys
import time
import uuid
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parent.parent
API_DIR = ROOT_DIR / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))


@pytest.fixture
def isolated_app(tmp_path, monkeypatch):
    db_file = tmp_path / "test_phase5.db"
    monkeypatch.setenv("DATABASE_PATH", str(db_file))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
    monkeypatch.delenv("UPSTASH_REDIS_REST_URL", raising=False)
    monkeypatch.delenv("UPSTASH_REDIS_REST_TOKEN", raising=False)
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("JWT_SECRET", "phase5-test-jwt-secret-with-plenty-of-entropy-123456")
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("VERCEL_ENV", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    import auth
    import database
    import index
    import rate_limit

    importlib.reload(auth)
    importlib.reload(rate_limit)
    database._db_initialized = False
    database._last_db_error = None
    database.init_db(raise_on_error=True, force=True)

    with TestClient(index.app, raise_server_exceptions=False) as client:
        yield client, database, index, rate_limit


class TestServerlessRateLimiting:
    def test_login_rate_limit_blocks_brute_force_and_stores_hashed_keys_only(self, isolated_app):
        client, database, _, _ = isolated_app

        # Up to 10 login attempts allowed in window; 11th returns 429 with Retry-After
        for _ in range(10):
            res = client.post(
                "/api/auth/login",
                json={"email": "victim@example.com", "password": "wrongpassword"},
                headers={"X-Forwarded-For": "203.0.113.10"},
            )
            assert res.status_code == 401

        blocked = client.post(
            "/api/auth/login",
            json={"email": "victim@example.com", "password": "wrongpassword"},
            headers={"X-Forwarded-For": "203.0.113.10"},
        )
        assert blocked.status_code == 429
        assert "Retry-After" in blocked.headers
        assert int(blocked.headers["Retry-After"]) >= 1
        assert "too many" in blocked.json()["error"].lower()

        # Verify another client IP is unaffected
        other_ip = client.post(
            "/api/auth/login",
            json={"email": "victim@example.com", "password": "wrongpassword"},
            headers={"X-Forwarded-For": "203.0.113.99"},
        )
        assert other_ip.status_code == 401

        # Verify zero PII (emails, IPs, passwords) stored in rate_limits table
        conn = database.get_connection()
        try:
            rows = conn.execute("SELECT bucket_key FROM rate_limits").fetchall()
            assert len(rows) >= 1
            for r in rows:
                bk = r["bucket_key"]
                assert "victim@example.com" not in bk
                assert "203.0.113" not in bk
                assert "wrongpassword" not in bk
                assert bk.startswith("auth_login:")
        finally:
            conn.close()

    def test_register_and_ai_endpoint_separate_category_limits(self, isolated_app):
        client, _, _, rate_limit = isolated_app

        # Register 5 accounts from one IP -> 6th blocked at 429
        tokens = []
        for idx in range(5):
            r = client.post(
                "/api/auth/register",
                json={"email": f"u{idx}@example.com", "password": "Password123!", "full_name": f"User {idx}"},
                headers={"X-Forwarded-For": "198.51.100.5"},
            )
            assert r.status_code == 201
            tokens.append(r.json()["token"])

        reg_blocked = client.post(
            "/api/auth/register",
            json={"email": "u99@example.com", "password": "Password123!", "full_name": "Extra User"},
            headers={"X-Forwarded-For": "198.51.100.5"},
        )
        assert reg_blocked.status_code == 429

        # AI chat budget is independent per authenticated user (20 msgs/5 min)
        user0_headers = {"Authorization": f"Bearer {tokens[0]}", "X-Forwarded-For": "198.51.100.5"}
        user1_headers = {"Authorization": f"Bearer {tokens[1]}", "X-Forwarded-For": "198.51.100.5"}

        for i in range(20):
            chat_res = client.post("/api/ai/chat", headers=user0_headers, json={"message": f"Rest question {i}"})
            assert chat_res.status_code == 200

        chat_blocked = client.post("/api/ai/chat", headers=user0_headers, json={"message": "One too many"})
        assert chat_blocked.status_code == 429

        # Different user still has full ai_chat quota
        other_user_chat = client.post("/api/ai/chat", headers=user1_headers, json={"message": "Hello coach"})
        assert other_user_chat.status_code == 200

        # Window expiration resets allowance cleanly
        with patch.object(rate_limit.time, "time", return_value=time.time() + 400):
            after_window = client.post("/api/ai/chat", headers=user0_headers, json={"message": "After window"})
            assert after_window.status_code == 200

    def test_upstash_redis_optional_backend_and_db_fallback(self, isolated_app, monkeypatch):
        _, _, _, rate_limit = isolated_app

        monkeypatch.setenv("UPSTASH_REDIS_REST_URL", "https://redis.example.com")
        monkeypatch.setenv("UPSTASH_REDIS_REST_TOKEN", "test-token")

        class FakeResp:
            def __init__(self, status_code, payload):
                self.status_code = status_code
                self._payload = payload

            def json(self):
                return self._payload

        class FakeHttpxClient:
            def __init__(self, *args, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def post(self, url, headers=None):
                if "/incr/" in url:
                    return FakeResp(200, {"result": 11})
                if "/ttl/" in url:
                    return FakeResp(200, {"result": 120})
                return FakeResp(200, {"result": 1})

        with patch.object(rate_limit.httpx, "Client", FakeHttpxClient):
            with pytest.raises(Exception) as exc_info:
                rate_limit.enforce_rate_limit(None, "auth_login", subject_id="test-user")
            assert exc_info.value.status_code == 429
            assert exc_info.value.headers["Retry-After"] == "120"

        # If Redis raises network error, rate limiter gracefully falls back to shared SQL store
        class BrokenClient(FakeHttpxClient):
            def post(self, url, headers=None):
                raise RuntimeError("Redis timeout")

        with patch.object(rate_limit.httpx, "Client", BrokenClient):
            out = rate_limit.enforce_rate_limit(None, "auth_login", subject_id="fallback-user")
            assert out["allowed"] is True


class TestUtcDateBoundariesAndHealth:
    def test_exact_7_day_and_30_day_utc_boundaries(self, isolated_app):
        client, database, _, _ = isolated_app
        r = client.post(
            "/api/auth/register",
            json={"email": "dates@example.com", "password": "Password123!", "full_name": "Date Tester"},
        )
        assert r.status_code == 201
        token = r.json()["token"]
        user_id = r.json()["user"]["id"]
        headers = {"Authorization": f"Bearer {token}"}

        today = datetime.datetime.now(datetime.timezone.utc).date()
        conn = database.get_connection()
        try:
            with conn:
                for offset in (0, 6, 7, 29, 30):
                    dt = datetime.datetime.combine(
                        today - datetime.timedelta(days=offset),
                        datetime.time(12, 0),
                        tzinfo=datetime.timezone.utc,
                    ).isoformat()
                    conn.execute(
                        """INSERT INTO workout_sessions
                           (id, user_id, day_name, workout_name, started_at, completed_at, total_duration_minutes, status)
                           VALUES (?,?,?,?,?,?,?,?)""",
                        (str(uuid.uuid4()), user_id, "Monday", f"Session-{offset}", dt, dt, 30, "completed"),
                    )
        finally:
            conn.close()

        stats = client.get("/api/workout/stats", headers=headers).json()
        # Rolling 7 days = today (0) + 6 days ago (6) = 2 workouts (NOT offset 7)
        assert stats["total_workouts"] == 5
        assert stats["this_week"] == 2

        summary = client.get("/api/progress/summary", headers=headers).json()
        # Rolling 30 days = offsets 0, 6, 7, 29 = 4 workouts (NOT offset 30)
        assert summary["workouts_this_month"] == 4
