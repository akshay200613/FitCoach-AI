from __future__ import annotations

import importlib
import json
import sqlite3
import sys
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
    """Provide a TestClient backed by an isolated temporary SQLite database."""
    db_file = tmp_path / "test_fitcoach.db"
    monkeypatch.setenv("DATABASE_PATH", str(db_file))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
    monkeypatch.setenv("JWT_SECRET", "test-jwt-secret-key-with-plenty-of-entropy-123456")
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("VERCEL_ENV", raising=False)

    import database
    import auth
    import index

    importlib.reload(auth)
    database._db_initialized = False
    database._last_db_error = None
    database.init_db(raise_on_error=True, force=True)

    with TestClient(index.app, raise_server_exceptions=False) as client:
        yield client, database, auth, index, db_file


def _register_and_headers(client: TestClient, email: str = "athlete@example.com") -> tuple[dict, str]:
    res = client.post(
        "/api/auth/register",
        json={"email": email, "password": "StrongPassword123", "full_name": "Alex Morgan"},
    )
    assert res.status_code == 201, res.text
    token = res.json()["token"]
    return {"Authorization": f"Bearer {token}"}, res.json()["user"]["id"]


class TestJWTSecretSecurity:
    def test_missing_jwt_secret_fails_in_production(self, monkeypatch):
        import auth

        monkeypatch.setenv("VERCEL", "1")
        monkeypatch.delenv("JWT_SECRET", raising=False)
        with pytest.raises(RuntimeError, match="JWT_SECRET"):
            auth.resolve_jwt_secret()

    def test_invalid_jwt_secret_fails(self, monkeypatch):
        import auth

        for bad in ("short", "your_jwt_secret_key_here", "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"):
            monkeypatch.setenv("JWT_SECRET", bad)
            with pytest.raises(RuntimeError, match="Invalid JWT_SECRET"):
                auth.resolve_jwt_secret()
                assert bad not in str(auth.resolve_jwt_secret)

    def test_dev_generates_ephemeral_secret_without_hardcoded_fallback(self, monkeypatch, caplog):
        import auth

        monkeypatch.delenv("VERCEL", raising=False)
        monkeypatch.delenv("VERCEL_ENV", raising=False)
        monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)
        monkeypatch.delenv("ENV", raising=False)
        monkeypatch.delenv("ENVIRONMENT", raising=False)
        monkeypatch.delenv("JWT_SECRET", raising=False)
        auth._DEV_JWT_SECRET = None

        with caplog.at_level("WARNING"):
            dev_secret = auth.resolve_jwt_secret()

        assert len(dev_secret) >= 64
        assert dev_secret != "228140238f218d0dcc7df396e944a63223feceaf4afe9519d10cad343b13fcb6"
        assert dev_secret not in caplog.text
        assert "ephemeral development secret" in caplog.text

    def test_customer_and_admin_share_validated_secret(self, isolated_app, monkeypatch):
        client, _, _, _, _ = isolated_app
        monkeypatch.setenv("ADMIN_EMAILS", "boss@fitcoach.ai")
        monkeypatch.setenv("ADMIN_PASSWORD", "SuperAdminPass!2026")

        res = client.post(
            "/api/admin/login",
            json={"email": "boss@fitcoach.ai", "password": "SuperAdminPass!2026"},
        )
        assert res.status_code == 200, res.text
        admin_token = res.json()["token"]
        me_res = client.get("/api/admin/me", headers={"Authorization": f"Bearer {admin_token}"})
        assert me_res.status_code == 200
        assert me_res.json()["admin"]["is_admin"] is True


class TestErrorSanitizationAndCORS:
    def test_unhandled_500_hides_internal_exception_details(self, isolated_app):
        client, _, _, _, _ = isolated_app
        headers, _ = _register_and_headers(client, "crash@example.com")
        secret_msg = "postgres://dbadmin:s3cr3t@internal-pg.local:5432/prod_db"

        with patch("routes.onboarding_routes.get_connection", side_effect=RuntimeError(secret_msg)):
            res = client.get("/api/onboarding/data", headers=headers)

        assert res.status_code == 500
        body = res.json()
        assert body == {"error": "Internal server error", "detail": "Internal server error"}
        assert secret_msg not in res.text
        assert "internal-pg" not in res.text

    def test_login_and_admin_login_503_do_not_leak_db_exceptions(self, isolated_app):
        client, _, _, _, _ = isolated_app
        sensitive = "FATAL: password authentication failed for host secret-db.supabase.co"

        with patch("routes.auth_routes.get_connection", side_effect=RuntimeError(sensitive)):
            res = client.post("/api/auth/login", json={"email": "a@b.com", "password": "password123"})
            assert res.status_code == 503
            assert sensitive not in res.text
            assert "secret-db" not in res.text

        with patch("routes.admin_routes.get_connection", side_effect=RuntimeError(sensitive)):
            res = client.post("/api/admin/login", json={"email": "a@b.com", "password": "password123"})
            assert res.status_code == 503
            assert sensitive not in res.text
            assert "secret-db" not in res.text

    def test_health_does_not_leak_raw_db_error(self, isolated_app):
        client, database, _, _, _ = isolated_app
        database._db_initialized = False
        with patch.object(database, "get_connection", side_effect=RuntimeError("host=secret.internal password=123")):
            res = client.get("/api/health")
            assert res.status_code == 200
            data = res.json()
            assert data["status"] == "DEGRADED"
            assert data["db_connected"] is False
            assert "secret.internal" not in res.text
            assert "password=123" not in res.text

    def test_cors_uses_allowed_origins_and_rejects_wildcard(self, monkeypatch):
        import index

        monkeypatch.setenv("ALLOWED_ORIGINS", "https://app.fitcoach.test, *, http://localhost:5173/")
        origins = index.get_allowed_origins()
        assert origins == ["https://app.fitcoach.test", "http://localhost:5173"]
        assert "*" not in origins

        monkeypatch.delenv("ALLOWED_ORIGINS", raising=False)
        default_origins = index.get_allowed_origins()
        assert "http://localhost:5173" in default_origins
        assert "https://fit-coach-ai-avvo.vercel.app" in default_origins
        assert "*" not in default_origins

    def test_cors_preflight_allows_configured_origin_and_blocks_unknown(self, isolated_app):
        client, _, _, _, _ = isolated_app
        ok = client.options(
            "/api/health",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
        assert ok.headers.get("access-control-allow-credentials") is None

        blocked = client.options(
            "/api/health",
            headers={
                "Origin": "https://evil.example.com",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert blocked.headers.get("access-control-allow-origin") is None

    def test_admin_password_uses_constant_time_compare(self, isolated_app, monkeypatch):
        import auth

        monkeypatch.setenv("ADMIN_EMAILS", "admin@fitcoach.ai")
        monkeypatch.setenv("ADMIN_PASSWORD", "ExactAdminPass123!")
        client, _, _, _, _ = isolated_app

        with patch.object(auth.hmac, "compare_digest", wraps=auth.hmac.compare_digest) as spy:
            bad = client.post(
                "/api/admin/login",
                json={"email": "admin@fitcoach.ai", "password": "WrongPassword123!"},
            )
            assert bad.status_code == 401
            assert spy.called


class TestInputValidation:
    def test_invalid_registration_inputs_rejected(self, isolated_app):
        client, _, _, _, _ = isolated_app

        invalid_payloads = [
            {"email": "not-an-email", "password": "StrongPassword123", "full_name": "Alex"},
            {"email": "alex@example.com", "password": "123", "full_name": "Alex"},
            {"email": "alex@example.com", "password": "StrongPassword123", "full_name": "A"},
            {"email": "alex@example.com", "password": "x" * 200, "full_name": "Alex"},
        ]
        for payload in invalid_payloads:
            res = client.post("/api/auth/register", json=payload)
            assert res.status_code == 422, f"Expected 422 for {payload}, got {res.status_code}: {res.text}"

    def test_invalid_onboarding_and_profile_updates_rejected(self, isolated_app):
        client, _, _, _, _ = isolated_app
        headers, _ = _register_and_headers(client)

        bad_profiles = [
            {"age": -5, "height_cm": 175, "current_weight_kg": 70, "target_weight_kg": 68},
            {"age": 200, "height_cm": 175, "current_weight_kg": 70, "target_weight_kg": 68},
            {"age": True, "height_cm": 175, "current_weight_kg": 70, "target_weight_kg": 68},
            {"age": 25, "height_cm": -175, "current_weight_kg": 70, "target_weight_kg": 68},
            {"age": 25, "height_cm": 175, "current_weight_kg": 5, "target_weight_kg": 68},
        ]
        for payload in bad_profiles:
            assert client.post("/api/onboarding/profile", headers=headers, json=payload).status_code == 422

        bad_prefs = [
            {"workout_location": "Gym", "workout_days_per_week": 0, "workout_duration": "45 min"},
            {"workout_location": "Gym", "workout_days_per_week": 9, "workout_duration": "45 min"},
            {"workout_location": "Gym", "workout_days_per_week": 4, "workout_duration": "-30"},
        ]
        for payload in bad_prefs:
            assert client.post("/api/onboarding/preferences", headers=headers, json=payload).status_code == 422

        bad_updates = [
            {"age": -1},
            {"height_cm": "not-a-number"},
            {"workout_days_per_week": 10},
            {"available_equipment": 12345},
            {"current_weight_kg": False},
        ]
        for payload in bad_updates:
            assert client.put("/api/onboarding/profile", headers=headers, json=payload).status_code == 422

        # Legitimate profile update preserves compatibility (including JSON string equipment)
        ok_update = client.put(
            "/api/onboarding/profile",
            headers=headers,
            json={
                "age": 29,
                "height_cm": 178,
                "current_weight_kg": 78.5,
                "workout_days_per_week": 4,
                "workout_duration": "45-60 mins",
                "available_equipment": '["Dumbbells", "Bench"]',
            },
        )
        assert ok_update.status_code == 200, ok_update.text

    def test_negative_measurements_and_workout_values_rejected(self, isolated_app):
        client, _, _, _, _ = isolated_app
        headers, _ = _register_and_headers(client, "lifter@example.com")

        for bad_meas in [
            {"weight_kg": -70},
            {"weight_kg": 0},
            {"waist_cm": -10},
            {"arm_cm": True},
            {"weight_kg": 1000},
        ]:
            assert client.post("/api/progress", headers=headers, json=bad_meas).status_code == 422

        start = client.post(
            "/api/workout/session/start",
            headers=headers,
            json={"day_name": "Monday", "workout_name": "Push"},
        )
        assert start.status_code == 200
        sid = start.json()["session_id"]

        for bad_set in [
            {"session_id": sid, "exercise_name": "Bench Press", "set_number": 0, "reps": 10, "weight_kg": 60},
            {"session_id": sid, "exercise_name": "Bench Press", "set_number": 1, "reps": -3, "weight_kg": 60},
            {"session_id": sid, "exercise_name": "Bench Press", "set_number": 1, "reps": 10, "weight_kg": -20},
            {"session_id": sid, "exercise_name": "Bench Press", "set_number": 1, "reps": True, "weight_kg": 20},
        ]:
            assert client.post("/api/workout/session/set", headers=headers, json=bad_set).status_code == 422

        assert (
            client.post(
                "/api/workout/session/complete",
                headers=headers,
                json={"session_id": sid, "total_duration_minutes": -15},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/workout/session/complete",
                headers=headers,
                json={"session_id": "nonexistent-session-id", "total_duration_minutes": 30},
            ).status_code
            == 404
        )


class TestMigrationsAndConnectionReuse:
    def test_migrations_run_idempotently_and_preserve_legacy_data(self, tmp_path, monkeypatch):
        legacy_db = tmp_path / "legacy.db"
        raw = sqlite3.connect(legacy_db)
        # Simulate pre-migration DB missing users.role and schema_migrations
        raw.execute(
            """
            CREATE TABLE users (
                id TEXT PRIMARY KEY,
                email TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL,
                full_name TEXT NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                onboarding_completed INTEGER DEFAULT 0
            )
            """
        )
        raw.execute(
            "INSERT INTO users (id, email, password, full_name) VALUES (?, ?, ?, ?)",
            ("legacy-1", "legacy@example.com", "hashed", "Legacy User"),
        )
        raw.commit()
        raw.close()

        monkeypatch.setenv("DATABASE_PATH", str(legacy_db))
        monkeypatch.delenv("DATABASE_URL", raising=False)
        import database

        database._db_initialized = False
        database.init_db(raise_on_error=True, force=True)

        conn = database.get_connection()
        try:
            applied = database.get_applied_migrations(conn)
            expected = {v for v, _, _ in database.MIGRATIONS}
            assert applied == expected

            user_row = conn.execute("SELECT id, email, role FROM users WHERE id = ?", ("legacy-1",)).fetchone()
            assert user_row is not None
            assert user_row["email"] == "legacy@example.com"
            assert user_row["role"] == "user"

            # Re-running migrations repeatedly is safe and applies nothing new
            second_run = database.run_migrations(conn, is_postgres=False)
            assert second_run == []
        finally:
            conn.close()

    def test_failed_migration_rolls_back_cleanly(self, isolated_app):
        _, database, _, _, _ = isolated_app
        conn = database.get_connection()
        try:
            def broken_migration(c, _is_pg):
                c.execute(
                    "INSERT INTO users (id, email, password, full_name) VALUES (?, ?, ?, ?)",
                    ("temp-u", "temp@example.com", "pw", "Temp"),
                )
                raise RuntimeError("Simulated migration failure")

            with pytest.raises(RuntimeError, match="Simulated migration failure"):
                database.run_migrations(
                    conn,
                    is_postgres=False,
                    migrations=[*database.MIGRATIONS, (99, "broken", broken_migration)],
                )

            assert 99 not in database.get_applied_migrations(conn)
            assert conn.execute("SELECT id FROM users WHERE id = ?", ("temp-u",)).fetchone() is None
        finally:
            conn.close()

    def test_routes_reuse_connection_for_activity_logging(self, isolated_app):
        client, database, auth_mod, _, _ = isolated_app

        open_calls = 0
        orig_get_conn = database.get_connection

        def counting_get_conn():
            nonlocal open_calls
            open_calls += 1
            return orig_get_conn()

        with patch.object(auth_mod, "get_connection", side_effect=counting_get_conn), \
             patch("routes.auth_routes.get_connection", side_effect=counting_get_conn), \
             patch("routes.onboarding_routes.get_connection", side_effect=counting_get_conn), \
             patch("routes.progress_routes.get_connection", side_effect=counting_get_conn), \
             patch("routes.workout_routes.get_connection", side_effect=counting_get_conn), \
             patch("routes.ai_routes.get_connection", side_effect=counting_get_conn), \
             patch("database.get_connection", side_effect=counting_get_conn):

            open_calls = 0
            headers, _ = _register_and_headers(client, "connreuse@example.com")
            # register opens 1 connection and reuses it for log_activity
            assert open_calls == 1

            open_calls = 0
            res = client.post(
                "/api/onboarding/profile",
                headers=headers,
                json={"age": 26, "height_cm": 175, "current_weight_kg": 72, "target_weight_kg": 70},
            )
            assert res.status_code == 200
            assert open_calls == 2  # 1 in get_current_user + 1 in save_profile (reused by log_activity)

            open_calls = 0
            res = client.post("/api/progress", headers=headers, json={"weight_kg": 71.5})
            assert res.status_code == 200
            assert open_calls == 2  # 1 in get_current_user + 1 in add_measurement (reused by log_activity)

            open_calls = 0
            res = client.post(
                "/api/workout/session/start",
                headers=headers,
                json={"day_name": "Monday", "workout_name": "Push"},
            )
            assert res.status_code == 200
            assert open_calls == 2  # 1 in get_current_user + 1 in start_session (reused by log_activity)

            open_calls = 0
            res = client.post("/api/ai/nutrition", headers=headers, json={"diet_preference": "vegetarian"})
            assert res.status_code == 200
            # get_current_user (1) + profile/goals lookup (1) + upsert+log_activity (1) = 3 (not 4)
            assert open_calls == 3  # get_current_user + lookup + upsert (reused by log_activity)
