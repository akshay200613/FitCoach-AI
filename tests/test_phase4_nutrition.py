from __future__ import annotations

import asyncio
import importlib
import json
import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parent.parent
API_DIR = ROOT_DIR / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))


@pytest.fixture
def isolated_app(tmp_path, monkeypatch):
    db_file = tmp_path / "test_phase4_nutrition.db"
    monkeypatch.setenv("DATABASE_PATH", str(db_file))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
    monkeypatch.setenv("JWT_SECRET", "phase4-test-jwt-secret-key-with-high-entropy-654321")
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("VERCEL_ENV", raising=False)

    import auth
    import database
    import index

    importlib.reload(auth)
    database._db_initialized = False
    database._last_db_error = None
    database.init_db(raise_on_error=True, force=True)

    with TestClient(index.app, raise_server_exceptions=False) as client:
        yield client, database, index, db_file


def _create_user_with_profile(
    client: TestClient,
    email: str = "nutri@example.com",
    *,
    age: int = 28,
    gender: str = "male",
    height_cm: float = 180,
    weight_kg: float = 80,
    target_weight_kg: float = 75,
    workout_days: int = 4,
    primary_goal: str = "Fat Loss",
) -> tuple[dict, str]:
    reg = client.post(
        "/api/auth/register",
        json={"email": email, "password": "StrongPassword123", "full_name": "Sam Taylor"},
    )
    assert reg.status_code == 201, reg.text
    token = reg.json()["token"]
    user_id = reg.json()["user"]["id"]
    headers = {"Authorization": f"Bearer {token}"}

    client.post(
        "/api/onboarding/profile",
        headers=headers,
        json={
            "age": age,
            "gender": gender,
            "height_cm": height_cm,
            "current_weight_kg": weight_kg,
            "target_weight_kg": target_weight_kg,
        },
    )
    client.post(
        "/api/onboarding/preferences",
        headers=headers,
        json={
            "workout_location": "Gym",
            "workout_days_per_week": workout_days,
            "workout_duration": "45-60 min",
            "available_equipment": ["Dumbbells"],
        },
    )
    client.post(
        "/api/onboarding/goals",
        headers=headers,
        json={"primary_goal": primary_goal, "target_timeline": "3 months"},
    )
    return headers, user_id


class TestNutritionPersistenceAndMigration:
    def test_nutrition_bmr_and_tdee_persist_across_reload_and_restart(self, isolated_app):
        client, database, index, _ = isolated_app
        headers, _ = _create_user_with_profile(client)

        post_res = client.post("/api/ai/nutrition", headers=headers, json={"diet_preference": "vegetarian"})
        assert post_res.status_code == 200, post_res.text
        created = post_res.json()["nutrition"]
        assert created["bmr"] > 0
        assert created["tdee"] >= created["bmr"]
        assert created["is_estimated"] is True

        # Repeated GET in same process returns persisted BMR & TDEE
        get1 = client.get("/api/ai/nutrition", headers=headers)
        assert get1.status_code == 200
        fetched1 = get1.json()["nutrition"]
        assert fetched1["bmr"] == created["bmr"]
        assert fetched1["tdee"] == created["tdee"]
        assert fetched1["daily_calories"] == created["daily_calories"]
        assert fetched1["diet_preference"] == "vegetarian"

        # Simulate serverless cold start / app restart
        database._db_initialized = False
        database.init_db(raise_on_error=True, force=True)
        with TestClient(index.app, raise_server_exceptions=False) as fresh_client:
            get2 = fresh_client.get("/api/ai/nutrition", headers=headers)
            assert get2.status_code == 200
            fetched2 = get2.json()["nutrition"]
            assert fetched2["bmr"] == created["bmr"]
            assert fetched2["tdee"] == created["tdee"]
            assert fetched2["daily_calories"] == created["daily_calories"]
            assert len(fetched2["meals"]) == 5

    def test_migration_003_preserves_legacy_nutrition_rows_and_handles_missing_bmr_tdee(self, tmp_path, monkeypatch):
        legacy_db = tmp_path / "legacy_nutri.db"
        raw = sqlite3.connect(legacy_db)
        raw.executescript(
            """
            CREATE TABLE users (
                id TEXT PRIMARY KEY,
                email TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL,
                full_name TEXT NOT NULL,
                role TEXT DEFAULT 'user',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                onboarding_completed INTEGER DEFAULT 0
            );
            CREATE TABLE user_profiles (
                id TEXT PRIMARY KEY,
                user_id TEXT UNIQUE NOT NULL,
                age INTEGER,
                gender TEXT,
                height_cm REAL,
                current_weight_kg REAL,
                target_weight_kg REAL,
                bmi REAL,
                fitness_experience TEXT,
                exercise_duration TEXT,
                workout_location TEXT,
                workout_days_per_week INTEGER,
                workout_duration TEXT,
                available_equipment TEXT DEFAULT '[]',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE nutrition_profiles (
                id TEXT PRIMARY KEY,
                user_id TEXT UNIQUE NOT NULL,
                diet_preference TEXT DEFAULT 'non-vegetarian',
                daily_calories REAL,
                protein_g REAL,
                carbs_g REAL,
                fats_g REAL,
                water_ml REAL,
                meal_plan TEXT DEFAULT '[]',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            INSERT INTO schema_migrations (version, name) VALUES (1, 'initial_schema'), (2, 'add_users_role');
            INSERT INTO users (id, email, password, full_name) VALUES ('u-leg', 'leg@example.com', 'pw', 'Legacy');
            INSERT INTO nutrition_profiles (id, user_id, diet_preference, daily_calories, protein_g, carbs_g, fats_g, water_ml, meal_plan)
            VALUES ('n-leg', 'u-leg', 'vegan', 2000, 120, 220, 60, 2500, '[]');
            """
        )
        raw.commit()
        raw.close()

        monkeypatch.setenv("DATABASE_PATH", str(legacy_db))
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("JWT_SECRET", "phase4-legacy-jwt-secret-with-plenty-of-entropy-123")

        import auth
        import database
        import index

        importlib.reload(auth)
        database._db_initialized = False
        database.init_db(raise_on_error=True, force=True)

        conn = database.get_connection()
        try:
            assert database.get_applied_migrations(conn) == {v for v, _, _ in database.MIGRATIONS}
            assert database.run_migrations(conn, is_postgres=False) == []
            row = conn.execute("SELECT * FROM nutrition_profiles WHERE user_id = ?", ("u-leg",)).fetchone()
            assert row["daily_calories"] == 2000
            assert row["bmr"] is None
            assert row["tdee"] is None
        finally:
            conn.close()

        token = auth.create_access_token("u-leg", "leg@example.com")
        with TestClient(index.app, raise_server_exceptions=False) as client:
            res = client.get("/api/ai/nutrition", headers={"Authorization": f"Bearer {token}"})
            assert res.status_code == 200
            nut = res.json()["nutrition"]
            assert nut["daily_calories"] == 2000
            assert nut["bmr"] is None
            assert nut["tdee"] is None
            assert any("legacy plan" in n.lower() for n in nut["notes"])


class TestNutritionCalculationSafetyAndAccuracy:
    @pytest.mark.parametrize(
        "ctx",
        [
            {"age": 30, "gender": "female", "height_cm": 155, "weight_kg": 50, "workout_days": 2, "goal": "Fat Loss", "diet_preference": "vegan"},
            {"age": 40, "gender": "male", "height_cm": 175, "weight_kg": 150, "workout_days": 3, "goal": "Fat Loss", "diet_preference": "non-vegetarian"},
            {"age": 24, "gender": "male", "height_cm": 182, "weight_kg": 76, "workout_days": 5, "goal": "Muscle Gain", "diet_preference": "eggetarian"},
            {"age": 35, "gender": "other", "height_cm": 170, "weight_kg": 68, "workout_days": 4, "goal": "Body Recomposition", "diet_preference": "vegetarian"},
        ],
    )
    def test_macro_calorie_and_meal_consistency_and_no_negative_carbs(self, ctx):
        from ai_engine import generate_nutrition_plan

        plan = asyncio.run(generate_nutrition_plan(ctx))
        assert plan["bmr"] > 0
        assert plan["tdee"] >= plan["bmr"]
        assert plan["carbs_g"] >= 50
        assert 50 <= plan["protein_g"] <= 240
        assert plan["fats_g"] >= 30
        assert 1500 <= plan["water_ml"] <= 4500

        # Exact calorie-to-macro consistency
        expected_cals = plan["protein_g"] * 4 + plan["carbs_g"] * 4 + plan["fats_g"] * 9
        assert plan["daily_calories"] == expected_cals

        # Exact meal-to-daily totals consistency
        meals = plan["meals"]
        assert len(meals) == 5
        assert sum(m["protein"] for m in meals) == plan["protein_g"]
        assert sum(m["carbs"] for m in meals) == plan["carbs_g"]
        assert sum(m["fats"] for m in meals) == plan["fats_g"]
        assert sum(m["calories"] for m in meals) == plan["daily_calories"]

        if ctx["diet_preference"] == "vegan":
            all_foods = " ".join(" ".join(m["foods"]).lower() for m in meals)
            assert "chicken" not in all_foods
            assert "paneer" not in all_foods
            assert "egg" not in all_foods

    def test_small_female_fat_loss_respects_safe_calorie_floor(self):
        from ai_engine import generate_nutrition_plan

        plan = asyncio.run(
            generate_nutrition_plan(
                {"age": 32, "gender": "female", "height_cm": 152, "weight_kg": 49, "workout_days": 2, "goal": "Fat Loss"}
            )
        )
        assert plan["daily_calories"] >= 1200
        assert plan["daily_calories"] >= plan["bmr"]
        assert plan["carbs_g"] >= 50

    def test_underweight_user_fat_loss_avoids_deficit_with_warning(self):
        from ai_engine import generate_nutrition_plan

        plan = asyncio.run(
            generate_nutrition_plan(
                {"age": 25, "gender": "female", "height_cm": 175, "weight_kg": 48, "workout_days": 3, "goal": "Fat Loss"}
            )
        )
        assert plan["daily_calories"] >= plan["tdee"]
        assert any("18.5" in n for n in plan["notes"])

    def test_missing_or_invalid_profile_metrics_rejected_explicitly(self, isolated_app):
        from ai_engine import NutritionCalculationError, generate_nutrition_plan

        bad_inputs = [
            {"age": None, "height_cm": 175, "weight_kg": 70, "workout_days": 3},
            {"age": 25, "height_cm": None, "weight_kg": 70, "workout_days": 3},
            {"age": 25, "height_cm": 175, "weight_kg": None, "workout_days": 3},
            {"age": 9, "height_cm": 175, "weight_kg": 70, "workout_days": 3},
            {"age": 25, "height_cm": 175, "weight_kg": 5, "workout_days": 3},
            {"age": 25, "height_cm": 175, "weight_kg": 70, "workout_days": 9},
        ]
        for bad in bad_inputs:
            with pytest.raises(NutritionCalculationError):
                asyncio.run(generate_nutrition_plan(bad))

        client, _, _, _ = isolated_app
        headers, _ = _create_user_with_profile(client, email="badpref@example.com")
        res = client.post("/api/ai/nutrition", headers=headers, json={"diet_preference": "carnivore-only"})
        assert res.status_code == 422
