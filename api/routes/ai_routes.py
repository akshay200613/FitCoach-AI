from __future__ import annotations
import re
import uuid
import json
from fastapi import APIRouter, HTTPException, Depends, Request
from pydantic import BaseModel, Field, field_validator
from database import get_connection, log_activity
from auth import get_current_user
from rate_limit import enforce_rate_limit
from ai_engine import (
    NutritionCalculationError,
    calculate_bmr_and_tdee,
    chat_with_ai,
    generate_nutrition_plan,
)

router = APIRouter(prefix="/ai", tags=["ai"])

DEFAULT_NUTRITION_NOTES = [
    "Calculated estimates use the Mifflin-St Jeor equation and your reported profile — they are not measured metabolic or nutritional intake data.",
    "Adjust portions based on how your body responds over 2-3 weeks.",
    "Prioritize whole, minimally processed foods when possible.",
    "Stay hydrated — drink water throughout the day.",
    "This is general educational guidance, not a medical prescription.",
]

_ALLOWED_DIET_PREFS = {"vegetarian", "non-vegetarian", "vegan", "eggetarian"}

_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+")


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)

    @field_validator("message")
    @classmethod
    def sanitize_and_validate_message(cls, v: str) -> str:
        cleaned = _CTRL_RE.sub(" ", v).strip()
        if not cleaned:
            raise ValueError("Message cannot be empty")
        if len(cleaned) > 2000:
            raise ValueError("Message cannot exceed 2000 characters")
        return cleaned


class NutritionRequest(BaseModel):
    diet_preference: str | None = Field(default="non-vegetarian", max_length=40)

    @field_validator("diet_preference")
    @classmethod
    def validate_diet_preference(cls, v: str | None) -> str:
        if v is None or not v.strip():
            return "non-vegetarian"
        clean = v.strip().lower()
        if clean not in _ALLOWED_DIET_PREFS:
            raise ValueError("diet_preference must be one of: vegetarian, non-vegetarian, vegan, eggetarian")
        return clean


@router.post("/chat")
async def chat(body: ChatRequest, request: Request, current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    enforce_rate_limit(request, "ai_chat", subject_id=user_id)
    clean_message = body.message
    conn = get_connection()
    try:
        profile = conn.execute("SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
        health = conn.execute("SELECT * FROM health_profiles WHERE user_id = ?", (user_id,)).fetchone()
        goals = conn.execute("SELECT * FROM fitness_goals WHERE user_id = ?", (user_id,)).fetchone()
        recent_sessions = conn.execute(
            "SELECT * FROM workout_sessions WHERE user_id = ? ORDER BY started_at DESC LIMIT 10",
            (user_id,),
        ).fetchall()
        completed_sets = conn.execute(
            """SELECT cs.exercise_name, cs.set_number, cs.reps, cs.weight_kg, cs.completed, cs.skipped, ws.started_at
               FROM completed_sets cs
               JOIN workout_sessions ws ON cs.session_id = ws.id
               WHERE ws.user_id = ?
               ORDER BY ws.started_at DESC, cs.set_number ASC
               LIMIT 60""",
            (user_id,),
        ).fetchall()
        measurements = conn.execute(
            "SELECT weight_kg, waist_cm, chest_cm, arm_cm, thigh_cm, hip_cm, measured_at FROM progress_measurements WHERE user_id = ? ORDER BY measured_at ASC LIMIT 20",
            (user_id,),
        ).fetchall()
        active_plan_row = conn.execute(
            "SELECT plan_data FROM workout_plans WHERE user_id = ? AND is_active = 1 LIMIT 1",
            (user_id,),
        ).fetchone()

        active_plan = None
        if active_plan_row and active_plan_row["plan_data"]:
            try:
                active_plan = json.loads(active_plan_row["plan_data"])
            except Exception:
                pass

        # Fetch prior conversation BEFORE inserting current message so it is never duplicated in prompt context
        history_rows = conn.execute(
            "SELECT role, content FROM ai_conversations WHERE user_id = ? ORDER BY created_at DESC LIMIT 20",
            (user_id,),
        ).fetchall()
        history = list(reversed(history_rows))

        user_msg_id = str(uuid.uuid4())
        with conn:
            conn.execute(
                "INSERT INTO ai_conversations (id, user_id, role, content) VALUES (?,?,?,?)",
                (user_msg_id, user_id, "user", clean_message),
            )
    finally:
        conn.close()

    context = {
        "profile": profile,
        "health": health,
        "goals": goals,
        "recentSessions": recent_sessions,
        "completedSets": completed_sets,
        "measurements": measurements,
        "activePlan": active_plan,
    }

    reply = await chat_with_ai(clean_message, context, history)

    conn = get_connection()
    try:
        ai_msg_id = str(uuid.uuid4())
        with conn:
            conn.execute(
                "INSERT INTO ai_conversations (id, user_id, role, content) VALUES (?,?,?,?)",
                (ai_msg_id, user_id, "assistant", reply),
            )

        log_activity(user_id, "AI_CHAT_SENT", "ai", f"Asked AI Coach: {clean_message[:80]}", conn=conn)
        return {"reply": reply}
    finally:
        conn.close()

@router.get("/history")
def get_ai_history(current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT id, role, content, created_at FROM ai_conversations WHERE user_id = ? ORDER BY created_at ASC LIMIT 100",
            (user_id,),
        ).fetchall()
        return {"conversations": rows}
    finally:
        conn.close()

@router.delete("/history")
def clear_ai_history(current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    conn = get_connection()
    try:
        with conn:
            conn.execute("DELETE FROM ai_conversations WHERE user_id = ?", (user_id,))
        log_activity(user_id, "AI_HISTORY_CLEARED", "ai", "Cleared AI Coach conversation history", conn=conn)
        return {"message": "History cleared"}
    finally:
        conn.close()

@router.post("/nutrition")
async def create_nutrition(body: NutritionRequest, request: Request, current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    enforce_rate_limit(request, "ai_generate", subject_id=user_id)
    conn = get_connection()
    try:
        profile = conn.execute("SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
        goals = conn.execute("SELECT * FROM fitness_goals WHERE user_id = ?", (user_id,)).fetchone()
    finally:
        conn.close()

    if not profile:
        raise HTTPException(status_code=400, detail="Complete your profile first")

    try:
        nutrition = await generate_nutrition_plan({
            "age": profile["age"],
            "gender": profile["gender"],
            "weight_kg": profile["current_weight_kg"],
            "height_cm": profile["height_cm"],
            "target_weight_kg": profile["target_weight_kg"],
            "goal": goals["primary_goal"] if goals else "general fitness",
            "diet_preference": body.diet_preference or "non-vegetarian",
            "fitness_experience": profile["fitness_experience"],
            "workout_days": profile["workout_days_per_week"],
        })
    except NutritionCalculationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    diet_pref = nutrition.get("diet_preference") or body.diet_preference or "non-vegetarian"
    conn = get_connection()
    try:
        existing = conn.execute("SELECT id FROM nutrition_profiles WHERE user_id = ?", (user_id,)).fetchone()
        with conn:
            if existing:
                conn.execute(
                    """UPDATE nutrition_profiles 
                       SET diet_preference=?, daily_calories=?, bmr=?, tdee=?, protein_g=?, carbs_g=?, fats_g=?, water_ml=?, meal_plan=?, updated_at=CURRENT_TIMESTAMP 
                       WHERE user_id=?""",
                    (
                        diet_pref,
                        nutrition["daily_calories"],
                        nutrition["bmr"],
                        nutrition["tdee"],
                        nutrition["protein_g"],
                        nutrition["carbs_g"],
                        nutrition["fats_g"],
                        nutrition["water_ml"],
                        json.dumps(nutrition.get("meals") or []),
                        user_id,
                    ),
                )
            else:
                conn.execute(
                    """INSERT INTO nutrition_profiles (id, user_id, diet_preference, daily_calories, bmr, tdee, protein_g, carbs_g, fats_g, water_ml, meal_plan) 
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        str(uuid.uuid4()),
                        user_id,
                        diet_pref,
                        nutrition["daily_calories"],
                        nutrition["bmr"],
                        nutrition["tdee"],
                        nutrition["protein_g"],
                        nutrition["carbs_g"],
                        nutrition["fats_g"],
                        nutrition["water_ml"],
                        json.dumps(nutrition.get("meals") or []),
                    ),
                )

        log_activity(user_id, "NUTRITION_GENERATED", "ai", f"Generated {diet_pref} plan ({nutrition['daily_calories']} kcal)", conn=conn)
        return {"nutrition": nutrition}
    finally:
        conn.close()

@router.get("/nutrition")
def get_nutrition(current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    conn = get_connection()
    try:
        data = conn.execute("SELECT * FROM nutrition_profiles WHERE user_id = ?", (user_id,)).fetchone()
        if not data:
            return {"nutrition": None}

        meals = []
        if data.get("meal_plan"):
            try:
                meals = json.loads(data["meal_plan"])
            except Exception:
                meals = []

        notes = list(DEFAULT_NUTRITION_NOTES)
        if data.get("bmr") is None or data.get("tdee") is None:
            profile = conn.execute("SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
            if profile:
                try:
                    calc_bmr, calc_tdee, _ = calculate_bmr_and_tdee(
                        weight_kg=profile.get("current_weight_kg"),
                        height_cm=profile.get("height_cm"),
                        age=profile.get("age"),
                        gender=profile.get("gender"),
                        workout_days=profile.get("workout_days_per_week"),
                    )
                    if data.get("bmr") is None:
                        data["bmr"] = calc_bmr
                    if data.get("tdee") is None:
                        data["tdee"] = calc_tdee
                    data["bmr_tdee_backfilled_estimate"] = True
                except NutritionCalculationError:
                    notes.append("Legacy plan: BMR and TDEE were not stored when this plan was created.")
            else:
                notes.append("Legacy plan: BMR and TDEE were not stored when this plan was created.")

        data["meal_plan"] = meals
        data["meals"] = meals
        data["notes"] = notes
        data["is_estimated"] = True
        data["estimation_method"] = "Mifflin-St Jeor equation (calculated estimate)"
        return {"nutrition": data}
    finally:
        conn.close()
