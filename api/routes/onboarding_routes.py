from __future__ import annotations
import re
import uuid
import json
from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel, Field, field_validator
from database import get_connection, log_activity
from auth import get_current_user

router = APIRouter(prefix="/onboarding", tags=["onboarding"])

_PURE_NUMBER_RE = re.compile(r"^\s*-?\d+(?:\.\d+)?\s*$")


def _reject_bool(v):
    if isinstance(v, bool):
        raise ValueError("Numeric value cannot be a boolean")
    return v


def _validate_duration_text(v: str | None) -> str | None:
    if v is None:
        return None
    text = v.strip()
    if not text:
        return None
    if text.startswith("-"):
        raise ValueError("Workout duration cannot be negative")
    if _PURE_NUMBER_RE.match(text):
        num = float(text)
        if num <= 0 or num > 300:
            raise ValueError("Workout duration must be between 1 and 300 minutes")
    return text


class ProfileRequest(BaseModel):
    full_name: str | None = Field(default=None, max_length=100)
    age: int | None = Field(default=None, ge=13, le=120)
    gender: str | None = Field(default=None, max_length=50)
    height_cm: float | None = Field(default=None, ge=50, le=300)
    current_weight_kg: float | None = Field(default=None, ge=20, le=500)
    target_weight_kg: float | None = Field(default=None, ge=20, le=500)

    @field_validator("age", "height_cm", "current_weight_kg", "target_weight_kg", mode="before")
    @classmethod
    def check_not_bool(cls, v):
        return _reject_bool(v)

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        clean = v.strip()
        if not clean:
            return None
        if len(clean) < 2:
            raise ValueError("Full name must be at least 2 characters")
        return clean


class HealthRequest(BaseModel):
    medical_conditions: str | None = Field(default="", max_length=1000)
    injuries: str | None = Field(default="", max_length=1000)
    joint_pain: str | None = Field(default="", max_length=1000)
    exercises_to_avoid: str | None = Field(default="", max_length=1000)
    physically_active: int | bool | None = 0
    additional_info: str | None = Field(default="", max_length=1000)


class ExperienceRequest(BaseModel):
    fitness_experience: str | None = Field(default=None, max_length=50)
    exercise_duration: str | None = Field(default=None, max_length=64)

    @field_validator("exercise_duration")
    @classmethod
    def validate_exercise_duration(cls, v: str | None) -> str | None:
        return _validate_duration_text(v)


class PreferencesRequest(BaseModel):
    workout_location: str | None = Field(default=None, max_length=100)
    workout_days_per_week: int | None = Field(default=None, ge=1, le=7)
    workout_duration: str | None = Field(default=None, max_length=64)
    available_equipment: list[str] | None = Field(default_factory=list, max_length=50)

    @field_validator("workout_days_per_week", mode="before")
    @classmethod
    def check_days_not_bool(cls, v):
        return _reject_bool(v)

    @field_validator("workout_duration")
    @classmethod
    def validate_workout_duration(cls, v: str | None) -> str | None:
        return _validate_duration_text(v)


class GoalsRequest(BaseModel):
    primary_goal: str = Field(..., min_length=1, max_length=100)
    secondary_goal: str | None = Field(default=None, max_length=100)
    target_timeline: str | None = Field(default=None, max_length=64)


class UpdateProfileRequest(BaseModel):
    full_name: str | None = Field(default=None, max_length=100)
    age: int | None = Field(default=None, ge=13, le=120)
    gender: str | None = Field(default=None, max_length=50)
    height_cm: float | None = Field(default=None, ge=50, le=300)
    current_weight_kg: float | None = Field(default=None, ge=20, le=500)
    target_weight_kg: float | None = Field(default=None, ge=20, le=500)
    fitness_experience: str | None = Field(default=None, max_length=50)
    exercise_duration: str | None = Field(default=None, max_length=64)
    workout_location: str | None = Field(default=None, max_length=100)
    workout_days_per_week: int | None = Field(default=None, ge=1, le=7)
    workout_duration: str | None = Field(default=None, max_length=64)
    available_equipment: list[str] | str | None = None

    @field_validator(
        "age",
        "height_cm",
        "current_weight_kg",
        "target_weight_kg",
        "workout_days_per_week",
        mode="before",
    )
    @classmethod
    def check_numeric_not_bool(cls, v):
        return _reject_bool(v)

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        clean = v.strip()
        if not clean:
            return None
        if len(clean) < 2:
            raise ValueError("Full name must be at least 2 characters")
        return clean

    @field_validator("workout_duration", "exercise_duration")
    @classmethod
    def validate_durations(cls, v: str | None) -> str | None:
        return _validate_duration_text(v)

    @field_validator("available_equipment")
    @classmethod
    def validate_equipment(cls, v):
        if v is None:
            return None
        if isinstance(v, list):
            if len(v) > 50:
                raise ValueError("Too many equipment items")
            cleaned = []
            for item in v:
                if not isinstance(item, str):
                    raise ValueError("Equipment items must be strings")
                stripped = item.strip()
                if stripped:
                    cleaned.append(stripped[:100])
            return cleaned
        if isinstance(v, str):
            if len(v) > 1000:
                raise ValueError("Equipment field is too long")
            return v
        raise ValueError("available_equipment must be a list of strings or a JSON string")

@router.post("/profile")
def save_profile(body: ProfileRequest, current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    bmi = None
    if body.height_cm and body.current_weight_kg and body.height_cm > 0:
        height_m = body.height_cm / 100.0
        bmi = round(body.current_weight_kg / (height_m * height_m), 1)

    conn = get_connection()
    try:
        existing = conn.execute("SELECT id FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
        with conn:
            if body.full_name and body.full_name.strip():
                conn.execute(
                    "UPDATE users SET full_name=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (body.full_name.strip(), user_id),
                )
            if existing:
                conn.execute(
                    """UPDATE user_profiles 
                       SET age=?, gender=?, height_cm=?, current_weight_kg=?, target_weight_kg=?, bmi=?, updated_at=CURRENT_TIMESTAMP 
                       WHERE user_id=?""",
                    (body.age, body.gender, body.height_cm, body.current_weight_kg, body.target_weight_kg, bmi, user_id),
                )
            else:
                conn.execute(
                    """INSERT INTO user_profiles (id, user_id, age, gender, height_cm, current_weight_kg, target_weight_kg, bmi) 
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (str(uuid.uuid4()), user_id, body.age, body.gender, body.height_cm, body.current_weight_kg, body.target_weight_kg, bmi),
                )
        log_activity(user_id, "PROFILE_SAVED", "onboarding", f"Saved personal metrics (BMI: {bmi})", conn=conn)
        return {"message": "Profile saved", "bmi": bmi}
    finally:
        conn.close()

@router.post("/health")
def save_health(body: HealthRequest, current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    active_int = 1 if body.physically_active else 0
    conn = get_connection()
    try:
        existing = conn.execute("SELECT id FROM health_profiles WHERE user_id = ?", (user_id,)).fetchone()
        with conn:
            if existing:
                conn.execute(
                    """UPDATE health_profiles 
                       SET medical_conditions=?, injuries=?, joint_pain=?, exercises_to_avoid=?, physically_active=?, additional_info=?, updated_at=CURRENT_TIMESTAMP 
                       WHERE user_id=?""",
                    (body.medical_conditions or "", body.injuries or "", body.joint_pain or "", body.exercises_to_avoid or "", active_int, body.additional_info or "", user_id),
                )
            else:
                conn.execute(
                    """INSERT INTO health_profiles (id, user_id, medical_conditions, injuries, joint_pain, exercises_to_avoid, physically_active, additional_info) 
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (str(uuid.uuid4()), user_id, body.medical_conditions or "", body.injuries or "", body.joint_pain or "", body.exercises_to_avoid or "", active_int, body.additional_info or ""),
                )
        log_activity(user_id, "HEALTH_UPDATED", "onboarding", "Updated health & injury assessment", conn=conn)
        return {"message": "Health profile saved"}
    finally:
        conn.close()

@router.post("/experience")
def save_experience(body: ExperienceRequest, current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    conn = get_connection()
    try:
        existing = conn.execute("SELECT id FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
        with conn:
            if existing:
                conn.execute(
                    "UPDATE user_profiles SET fitness_experience=?, exercise_duration=?, updated_at=CURRENT_TIMESTAMP WHERE user_id=?",
                    (body.fitness_experience, body.exercise_duration, user_id),
                )
            else:
                conn.execute(
                    "INSERT INTO user_profiles (id, user_id, fitness_experience, exercise_duration) VALUES (?,?,?,?)",
                    (str(uuid.uuid4()), user_id, body.fitness_experience, body.exercise_duration),
                )
        log_activity(user_id, "EXPERIENCE_UPDATED", "onboarding", f"Set fitness experience: {body.fitness_experience}", conn=conn)
        return {"message": "Experience saved"}
    finally:
        conn.close()

@router.post("/preferences")
def save_preferences(body: PreferencesRequest, current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    eq_json = json.dumps(body.available_equipment or [])
    conn = get_connection()
    try:
        existing = conn.execute("SELECT id FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
        with conn:
            if existing:
                conn.execute(
                    "UPDATE user_profiles SET workout_location=?, workout_days_per_week=?, workout_duration=?, available_equipment=?, updated_at=CURRENT_TIMESTAMP WHERE user_id=?",
                    (body.workout_location, body.workout_days_per_week, body.workout_duration, eq_json, user_id),
                )
            else:
                conn.execute(
                    "INSERT INTO user_profiles (id, user_id, workout_location, workout_days_per_week, workout_duration, available_equipment) VALUES (?,?,?,?,?,?)",
                    (str(uuid.uuid4()), user_id, body.workout_location, body.workout_days_per_week, body.workout_duration, eq_json),
                )
        log_activity(user_id, "PREFERENCES_UPDATED", "onboarding", f"{body.workout_days_per_week} days/wk at {body.workout_location}", conn=conn)
        return {"message": "Preferences saved"}
    finally:
        conn.close()

@router.post("/goals")
def save_goals(body: GoalsRequest, current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    conn = get_connection()
    try:
        existing = conn.execute("SELECT id FROM fitness_goals WHERE user_id = ?", (user_id,)).fetchone()
        with conn:
            if existing:
                conn.execute(
                    "UPDATE fitness_goals SET primary_goal=?, secondary_goal=?, target_timeline=?, updated_at=CURRENT_TIMESTAMP WHERE user_id=?",
                    (body.primary_goal, body.secondary_goal, body.target_timeline, user_id),
                )
            else:
                conn.execute(
                    "INSERT INTO fitness_goals (id, user_id, primary_goal, secondary_goal, target_timeline) VALUES (?,?,?,?,?)",
                    (str(uuid.uuid4()), user_id, body.primary_goal, body.secondary_goal, body.target_timeline),
                )
            conn.execute("UPDATE users SET onboarding_completed = 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (user_id,))
        log_activity(user_id, "GOALS_UPDATED", "onboarding", f"Primary goal: {body.primary_goal}", conn=conn)
        return {"message": "Goals saved"}
    finally:
        conn.close()

@router.get("/data")
def get_onboarding_data(current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    conn = get_connection()
    try:
        profile = conn.execute("SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
        health = conn.execute("SELECT * FROM health_profiles WHERE user_id = ?", (user_id,)).fetchone()
        goals = conn.execute("SELECT * FROM fitness_goals WHERE user_id = ?", (user_id,)).fetchone()

        return {
            "profile": profile,
            "health": health,
            "goals": goals,
        }
    finally:
        conn.close()

@router.put("/profile")
def update_profile(body: UpdateProfileRequest, current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    fields = body.model_dump(exclude_unset=True)
    conn = get_connection()
    try:
        profile = conn.execute("SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
        with conn:
            if "full_name" in fields and isinstance(fields["full_name"], str) and fields["full_name"].strip():
                conn.execute(
                    "UPDATE users SET full_name=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (fields["full_name"].strip(), user_id),
                )

            if not profile:
                conn.execute(
                    "INSERT INTO user_profiles (id, user_id) VALUES (?, ?)",
                    (str(uuid.uuid4()), user_id),
                )
                profile = conn.execute("SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()

            updates = []
            values = []

            allowed = [
                'age', 'gender', 'height_cm', 'current_weight_kg', 'target_weight_kg',
                'fitness_experience', 'exercise_duration', 'workout_location',
                'workout_days_per_week', 'workout_duration'
            ]
            for key in allowed:
                if key in fields:
                    updates.append(f"{key}=?")
                    values.append(fields[key])

            if 'available_equipment' in fields and fields['available_equipment'] is not None:
                updates.append("available_equipment=?")
                val = fields['available_equipment']
                values.append(json.dumps(val) if not isinstance(val, str) else val)

            h = fields.get("height_cm") if "height_cm" in fields else profile["height_cm"]
            w = fields.get("current_weight_kg") if "current_weight_kg" in fields else profile["current_weight_kg"]
            if h and w and float(h) > 0:
                h_m = float(h) / 100.0
                bmi = round(float(w) / (h_m * h_m), 1)
                updates.append("bmi=?")
                values.append(bmi)

            if updates:
                updates.append("updated_at=CURRENT_TIMESTAMP")
                values.append(user_id)
                conn.execute(f"UPDATE user_profiles SET {', '.join(updates)} WHERE user_id=?", tuple(values))

        log_activity(user_id, "PROFILE_UPDATED", "profile", f"Updated profile fields: {', '.join(fields.keys())}", conn=conn)
        return {"message": "Profile updated"}
    finally:
        conn.close()
