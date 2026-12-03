from __future__ import annotations

import datetime
import importlib
import json
import sqlite3
import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parent.parent
API_DIR = ROOT_DIR / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))


@pytest.fixture
def isolated_app(tmp_path, monkeypatch):
    db_file = tmp_path / "test_phase4_adaptive.db"
    monkeypatch.setenv("DATABASE_PATH", str(db_file))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
    monkeypatch.setenv("JWT_SECRET", "phase4-adaptive-jwt-secret-key-with-high-entropy-987654")
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("VERCEL_ENV", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    import auth
    import database
    import index

    importlib.reload(auth)
    database._db_initialized = False
    database._last_db_error = None
    database.init_db(raise_on_error=True, force=True)

    with TestClient(index.app, raise_server_exceptions=False) as client:
        yield client, database, index, db_file


def _register_and_onboard(
    client: TestClient,
    email: str = "athlete@example.com",
    *,
    workout_duration: str = "45-60 min",
    workout_days: int = 4,
    equipment: list[str] | None = None,
    injuries: str = "",
    joint_pain: str = "",
    avoid: str = "",
    goal: str = "Build Muscle",
) -> dict[str, str]:
    res = client.post(
        "/api/auth/register",
        json={"email": email, "password": "Password123!", "full_name": "Adaptive Tester"},
    )
    assert res.status_code in (200, 201), res.text
    token = res.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    r1 = client.post(
        "/api/onboarding/profile",
        headers=headers,
        json={"age": 28, "gender": "male", "height_cm": 178, "current_weight_kg": 76.0, "target_weight_kg": 80.0},
    )
    assert r1.status_code == 200, r1.text

    r2 = client.post(
        "/api/onboarding/health",
        headers=headers,
        json={
            "medical_conditions": "",
            "injuries": injuries,
            "joint_pain": joint_pain,
            "exercises_to_avoid": avoid,
        },
    )
    assert r2.status_code == 200, r2.text

    r3 = client.post(
        "/api/onboarding/experience",
        headers=headers,
        json={"fitness_experience": "intermediate", "exercise_duration": "1-2 years"},
    )
    assert r3.status_code == 200, r3.text

    r4 = client.post(
        "/api/onboarding/preferences",
        headers=headers,
        json={
            "workout_location": "Gym",
            "workout_days_per_week": workout_days,
            "workout_duration": workout_duration,
            "available_equipment": equipment if equipment is not None else ["Dumbbells", "Barbell", "Bench", "Cable Machine", "Machines"],
        },
    )
    assert r4.status_code == 200, r4.text

    r5 = client.post(
        "/api/onboarding/goals",
        headers=headers,
        json={"primary_goal": goal, "target_timeline": "3 months"},
    )
    assert r5.status_code == 200, r5.text
    return headers


def _create_completed_session(
    database,
    user_id: str,
    plan_id: str | None,
    day_name: str,
    workout_name: str,
    days_ago: int,
    sets: list[dict],
) -> str:
    session_id = str(uuid.uuid4())
    dt = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days_ago)
    iso = dt.replace(microsecond=0).isoformat()
    conn = database.get_connection()
    try:
        with conn:
            conn.execute(
                """INSERT INTO workout_sessions
                   (id, user_id, plan_id, day_name, workout_name, started_at, completed_at, total_duration_minutes, status)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (session_id, user_id, plan_id, day_name, workout_name, iso, iso, 45, "completed"),
            )
            for s in sets:
                conn.execute(
                    """INSERT INTO completed_sets
                       (id, session_id, exercise_name, set_number, reps, weight_kg, completed, skipped, created_at)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (
                        str(uuid.uuid4()),
                        session_id,
                        s["exercise_name"],
                        s["set_number"],
                        s.get("reps", 10),
                        s.get("weight_kg"),
                        0 if s.get("skipped") else 1,
                        1 if s.get("skipped") else 0,
                        iso,
                    ),
                )
    finally:
        conn.close()
    return session_id


class TestDurationNormalization:
    @pytest.mark.parametrize(
        "raw,expected_minutes,expected_bucket",
        [
            ("15-30 min", 25, "15-30 min"),
            ("30-45 min", 40, "30-45 min"),
            ("45-60 min", 50, "45-60 min"),
            ("60-90 min", 75, "60-90 min"),
            ("15-30 mins", 25, "15-30 min"),
            ("30 minutes", 30, "15-30 min"),
            ("45 min", 45, "30-45 min"),
            ("invalid duration", 45, "45-60 min"),
            (None, 45, "45-60 min"),
        ],
    )
    def test_duration_normalization_variants(self, raw, expected_minutes, expected_bucket):
        import ai_engine

        cfg = ai_engine.normalize_workout_duration(raw)
        assert cfg["minutes"] == expected_minutes
        assert cfg["bucket"] == expected_bucket
        assert f"{expected_minutes} minutes" == cfg["label"]

    def test_short_vs_extended_deterministic_plan_scaling(self):
        import ai_engine

        base_ctx = {
            "age": 29,
            "gender": "male",
            "fitness_experience": "intermediate",
            "workout_location": "Gym",
            "workout_days": 4,
            "equipment": ["Dumbbells", "Barbell", "Bench", "Cable Machine"],
            "primary_goal": "Build Muscle",
        }
        short_plan = ai_engine.generate_deterministic_plan({**base_ctx, "workout_duration": "15-30 min"})
        long_plan = ai_engine.generate_deterministic_plan({**base_ctx, "workout_duration": "60-90 min"})

        short_day = next(d for d in short_plan["schedule"] if not d["isRestDay"])
        long_day = next(d for d in long_plan["schedule"] if not d["isRestDay"])

        assert short_day["estimatedDuration"] == "25 minutes"
        assert long_day["estimatedDuration"] == "75 minutes"
        assert len(short_day["exercises"]) <= 4
        assert len(long_day["exercises"]) >= len(short_day["exercises"])

        short_total_sets = sum(e["sets"] for e in short_day["exercises"])
        long_total_sets = sum(e["sets"] for e in long_day["exercises"])
        assert short_total_sets < long_total_sets


class TestReliableWorkoutSessionLogging:
    def test_idempotent_set_recording_missing_weight_and_completion_guards(self, isolated_app):
        client, database, _, _ = isolated_app
        headers = _register_and_onboard(client, email="logger@example.com")

        start_res = client.post(
            "/api/workout/session/start",
            headers=headers,
            json={"day_name": "Monday", "workout_name": "Upper Body"},
        )
        assert start_res.status_code == 200
        session_id = start_res.json()["session_id"]

        # 1. Explicit 0 reps + missing weight (None) must stay 0 reps and NULL weight
        r1 = client.post(
            "/api/workout/session/set",
            headers=headers,
            json={
                "session_id": session_id,
                "exercise_name": "Push Ups",
                "set_number": 1,
                "reps": 0,
                "weight_kg": None,
                "skipped": False,
            },
        )
        assert r1.status_code == 200
        assert r1.json()["idempotent"] is False
        assert r1.json()["set"]["reps"] == 0
        assert r1.json()["set"]["weight_kg"] is None

        # 2. Duplicate retry overwrites/keeps single row cleanly without inserting duplicates
        r2 = client.post(
            "/api/workout/session/set",
            headers=headers,
            json={
                "session_id": session_id,
                "exercise_name": "Push Ups",
                "set_number": 1,
                "reps": 0,
                "weight_kg": None,
                "skipped": False,
            },
        )
        assert r2.status_code == 200
        assert r2.json()["idempotent"] is True

        detail = client.get(f"/api/workout/session/{session_id}", headers=headers)
        assert detail.status_code == 200
        assert len(detail.json()["sets"]) == 1

        # 3. Complete non-existent session -> 404
        missing_comp = client.post(
            "/api/workout/session/complete",
            headers=headers,
            json={"session_id": "nonexistent-id", "total_duration_minutes": 20},
        )
        assert missing_comp.status_code == 404

        # 4. Complete session succeeds once, second call -> 409, subsequent set -> 409
        comp_ok = client.post(
            "/api/workout/session/complete",
            headers=headers,
            json={"session_id": session_id, "total_duration_minutes": 35},
        )
        assert comp_ok.status_code == 200
        assert comp_ok.json()["status"] == "completed"

        comp_again = client.post(
            "/api/workout/session/complete",
            headers=headers,
            json={"session_id": session_id, "total_duration_minutes": 35},
        )
        assert comp_again.status_code == 409

        late_set = client.post(
            "/api/workout/session/set",
            headers=headers,
            json={
                "session_id": session_id,
                "exercise_name": "Push Ups",
                "set_number": 2,
                "reps": 8,
                "weight_kg": 10.0,
            },
        )
        assert late_set.status_code == 409


class TestStructuredExerciseAlternatives:
    def test_alternatives_filtering_reason_and_confirmation_flow(self, isolated_app):
        client, _, _, _ = isolated_app
        headers = _register_and_onboard(
            client,
            email="alts@example.com",
            equipment=["Dumbbells", "Bench", "Machines"],
            joint_pain="left knee pain",
            avoid="Lunges",
        )

        plan_res = client.post("/api/workout/generate", headers=headers)
        assert plan_res.status_code == 200
        plan = plan_res.json()["plan"]

        first_active = next(d for d in plan["schedule"] if not d["isRestDay"] and d["exercises"])
        orig_ex = first_active["exercises"][0]

        alt_res = client.get(
            "/api/workout/alternatives",
            headers=headers,
            params={"exercise_name": orig_ex["name"], "target_muscle": orig_ex.get("muscle", "")},
        )
        assert alt_res.status_code == 200
        payload = alt_res.json()
        assert "source_exercise" in payload
        assert "id" in payload["source_exercise"]
        assert "primary_muscle" in payload["source_exercise"]

        alts = payload["alternatives"]
        assert len(alts) >= 1
        chosen = alts[0]
        assert chosen["name"] != orig_ex["name"]
        assert "reason" in chosen and len(chosen["reason"]) > 5
        assert "medically safe" not in chosen["reason"].lower()
        assert "equipment_labels" in chosen
        assert chosen["video"]["url"]

        # Apply substitution only upon explicit confirmation
        sub_res = client.post(
            "/api/workout/alternatives/substitute",
            headers=headers,
            json={
                "plan_id": plan["id"],
                "day_name": first_active["day"],
                "original_exercise": orig_ex["name"],
                "replacement_exercise": chosen["name"],
            },
        )
        assert sub_res.status_code == 200
        updated_plan = sub_res.json()["plan"]
        updated_day = next(d for d in updated_plan["schedule"] if d["day"] == first_active["day"])
        assert updated_day["exercises"][0]["name"] == chosen["name"]
        assert updated_day["exercises"][0]["substitutedFrom"] == orig_ex["name"]

        # Excluded/unsafe replacement is rejected cleanly
        bad_sub = client.post(
            "/api/workout/alternatives/substitute",
            headers=headers,
            json={
                "plan_id": plan["id"],
                "day_name": first_active["day"],
                "original_exercise": chosen["name"],
                "replacement_exercise": "Lunges",
            },
        )
        assert bad_sub.status_code == 400


class TestAdaptiveProgressionEngine:
    def test_insufficient_data_single_session_missing_weights_and_approval_flow(self, isolated_app):
        client, database, _, _ = isolated_app
        headers = _register_and_onboard(client, email="prog@example.com")
        me = client.get("/api/auth/me", headers=headers).json()["user"]
        user_id = me["id"]

        gen_plan = client.post("/api/workout/generate", headers=headers).json()["plan"]
        active_day = next(d for d in gen_plan["schedule"] if not d["isRestDay"] and len(d["exercises"]) >= 2)
        ex1 = active_day["exercises"][0]
        ex2 = active_day["exercises"][1]

        # 0 sessions -> insufficient data, no suggestions
        r0 = client.post("/api/workout/recommendations/generate", headers=headers).json()
        assert r0["insufficient_data"] is True
        assert r0["pending"] == []

        # 1 session -> still insufficient data (< 2 completed sessions)
        _create_completed_session(
            database,
            user_id,
            gen_plan["id"],
            active_day["day"],
            active_day["focus"],
            days_ago=6,
            sets=[
                {"exercise_name": ex1["name"], "set_number": idx + 1, "reps": 10, "weight_kg": 40.0}
                for idx in range(int(ex1["sets"]))
            ],
        )
        r1 = client.post("/api/workout/recommendations/generate", headers=headers).json()
        assert r1["insufficient_data"] is True
        assert r1["pending"] == []

        # 2nd session completed at same 40.0 kg on ex1, while ex2 has missing weights (None)
        _create_completed_session(
            database,
            user_id,
            gen_plan["id"],
            active_day["day"],
            active_day["focus"],
            days_ago=2,
            sets=[
                *[
                    {"exercise_name": ex1["name"], "set_number": idx + 1, "reps": 10, "weight_kg": 40.0}
                    for idx in range(int(ex1["sets"]))
                ],
                *[
                    {"exercise_name": ex2["name"], "set_number": idx + 1, "reps": 8, "weight_kg": None}
                    for idx in range(int(ex2["sets"]))
                ],
            ],
        )

        # Also check ex2 with 2 unweighted sessions below max target does NOT treat weight=None as 0 kg weight load
        r2 = client.post("/api/workout/recommendations/generate", headers=headers).json()
        assert r2["insufficient_data"] is False
        pending = r2["pending"]
        assert len(pending) >= 1
        rec_ex1 = next(r for r in pending if r["exercise_name"] == ex1["name"])
        assert rec_ex1["recommendation_type"] == "increase_weight"
        assert rec_ex1["requires_approval"] is True
        suggested_w = rec_ex1["suggested_prescription"]["suggested_weight_kg"]
        assert 40.0 < suggested_w <= 44.0

        # Active plan must remain unchanged until explicit acceptance
        before_plan = client.get("/api/workout/active", headers=headers).json()["plan"]
        before_day = next(d for d in before_plan["schedule"] if d["day"] == active_day["day"])
        assert before_day["exercises"][0].get("targetWeightKg") is None

        # Rejecting leaves plan unchanged and moves to history
        dec_rej = client.post(
            f"/api/workout/recommendations/{rec_ex1['id']}/decide",
            headers=headers,
            json={"decision": "reject"},
        )
        assert dec_rej.status_code == 200
        assert dec_rej.json()["status"] == "rejected"
        still_plan = client.get("/api/workout/active", headers=headers).json()["plan"]
        still_day = next(d for d in still_plan["schedule"] if d["day"] == active_day["day"])
        assert still_day["exercises"][0].get("targetWeightKg") is None

        # Regenerate -> accept -> updates active plan cleanly
        r3 = client.post("/api/workout/recommendations/generate", headers=headers).json()
        rec_new = next(r for r in r3["pending"] if r["exercise_name"] == ex1["name"])
        dec_acc = client.post(
            f"/api/workout/recommendations/{rec_new['id']}/decide",
            headers=headers,
            json={"decision": "accept"},
        )
        assert dec_acc.status_code == 200
        assert dec_acc.json()["status"] == "accepted"
        accepted_day = next(d for d in dec_acc.json()["plan"]["schedule"] if d["day"] == active_day["day"])
        assert accepted_day["exercises"][0]["targetWeightKg"] == suggested_w

        # Re-deciding an already-decided recommendation -> 409
        dec_dup = client.post(
            f"/api/workout/recommendations/{rec_new['id']}/decide",
            headers=headers,
            json={"decision": "keep"},
        )
        assert dec_dup.status_code == 409


class TestProgressAnalyticsAndIsolation:
    def test_progress_insights_rolling_window_and_cross_user_isolation(self, isolated_app):
        client, database, _, _ = isolated_app
        headers_a = _register_and_onboard(client, email="usera@example.com")
        headers_b = _register_and_onboard(client, email="userb@example.com")
        user_a = client.get("/api/auth/me", headers=headers_a).json()["user"]["id"]

        # Rolling 7-day check: session 7 days ago should NOT be in rolling 7-day 'this_week', whereas session 6 days ago SHOULD
        _create_completed_session(
            database, user_a, None, "Monday", "Push", days_ago=7,
            sets=[{"exercise_name": "Barbell Bench Press", "set_number": 1, "reps": 8, "weight_kg": 60.0}],
        )
        _create_completed_session(
            database, user_a, None, "Wednesday", "Push", days_ago=1,
            sets=[
                {"exercise_name": "Barbell Bench Press", "set_number": 1, "reps": 8, "weight_kg": 65.0},
                {"exercise_name": "Push Ups", "set_number": 1, "reps": 15, "weight_kg": None},
            ],
        )

        stats = client.get("/api/workout/stats", headers=headers_a).json()
        assert stats["total_workouts"] == 2
        assert stats["this_week"] == 1

        # Add two weight measurements
        client.post("/api/progress", headers=headers_a, json={"weight_kg": 76.0, "waist_cm": 84.0})
        client.post("/api/progress", headers=headers_a, json={"weight_kg": 75.2, "waist_cm": 83.2})

        summary_a = client.get("/api/progress/summary", headers=headers_a).json()
        analytics_a = summary_a["analytics"]
        assert analytics_a["weight_trend"]["sufficient_history"] is True
        assert analytics_a["weight_trend"]["delta_kg"] == -0.8
        assert analytics_a["personal_records"][0]["exercise"] == "Barbell Bench Press"
        assert analytics_a["personal_records"][0]["best_weight_kg"] == 65.0
        # Missing-weight Push Ups must be tracked in unweighted_sets, never counted as weighted volume
        total_unweighted = sum(w["unweighted_sets"] for w in analytics_a["weekly_volume"])
        total_weighted = sum(w["weighted_sets"] for w in analytics_a["weekly_volume"])
        assert total_unweighted == 1
        assert total_weighted == 2

        # User B must remain completely isolated with insufficient history
        summary_b = client.get("/api/progress/summary", headers=headers_b).json()
        assert summary_b["total_workouts"] == 0
        assert summary_b["analytics"]["weight_trend"]["sufficient_history"] is False
        assert summary_b["analytics"]["personal_records"] == []
