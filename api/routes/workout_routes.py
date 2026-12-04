from __future__ import annotations
import uuid
import json
import math
import datetime
from fastapi import APIRouter, HTTPException, Depends, Query, Request
from pydantic import BaseModel, Field, field_validator
from database import get_connection, log_activity
from auth import get_current_user
from rate_limit import enforce_rate_limit
from ai_engine import generate_workout_plan
from ai_schemas import validate_and_sanitize_plan
from exercise_catalog import (
    evaluate_exercise_safety,
    find_exercise_alternatives_with_reasons,
    get_exercise_metadata,
)
from exercise_videos import get_exercise_video, normalize_exercise_name
from progression_engine import (
    analyze_training_history,
    decide_recommendation,
    generate_and_persist_recommendations,
    list_user_recommendations,
)

router = APIRouter(prefix="/workout", tags=["workout"])

class StartSessionRequest(BaseModel):
    plan_id: str | None = Field(default=None, max_length=100)
    day_name: str = Field(..., min_length=1, max_length=50)
    workout_name: str = Field(..., min_length=1, max_length=150)


def _reject_bool_and_non_finite(v):
    if isinstance(v, bool):
        raise ValueError("Numeric value cannot be a boolean")
    if isinstance(v, float) and not math.isfinite(v):
        raise ValueError("Numeric value must be finite")
    return v


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


class RecordSetRequest(BaseModel):
    session_id: str = Field(..., min_length=1, max_length=100)
    exercise_name: str = Field(..., min_length=1, max_length=150)
    set_number: int = Field(..., ge=1, le=50)
    reps: int | None = Field(default=0, ge=0, le=1000)
    weight_kg: float | None = Field(default=None, ge=0.0, le=2000.0)
    skipped: bool | int | None = False

    @field_validator("exercise_name")
    @classmethod
    def normalize_exercise_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("exercise_name cannot be blank")
        return cleaned

    @field_validator("set_number", "reps", "weight_kg", mode="before")
    @classmethod
    def check_not_bool(cls, v):
        return _reject_bool_and_non_finite(v)


class CompleteSessionRequest(BaseModel):
    session_id: str = Field(..., min_length=1, max_length=100)
    total_duration_minutes: int | None = Field(default=0, ge=0, le=1440)

    @field_validator("total_duration_minutes", mode="before")
    @classmethod
    def check_not_bool(cls, v):
        return _reject_bool_and_non_finite(v)


class SubstituteExerciseRequest(BaseModel):
    plan_id: str | None = Field(default=None, max_length=100)
    day_name: str = Field(..., min_length=1, max_length=60)
    original_exercise: str = Field(..., min_length=1, max_length=150)
    replacement_exercise: str = Field(..., min_length=1, max_length=150)

    @field_validator("day_name", "original_exercise", "replacement_exercise")
    @classmethod
    def strip_required_text(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Field cannot be blank")
        return cleaned


class RecommendationDecisionRequest(BaseModel):
    decision: str = Field(..., min_length=1, max_length=20)

    @field_validator("decision")
    @classmethod
    def validate_decision(cls, v: str) -> str:
        norm = v.strip().lower()
        if norm not in {"accept", "reject", "keep"}:
            raise ValueError("decision must be 'accept', 'reject', or 'keep'")
        return norm


def _load_user_fitness_context(conn, user_id: str, fallback_name: str = "Athlete") -> tuple[dict | None, dict | None, dict]:
    profile = conn.execute("SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
    health = conn.execute("SELECT * FROM health_profiles WHERE user_id = ?", (user_id,)).fetchone()
    goals = conn.execute("SELECT * FROM fitness_goals WHERE user_id = ?", (user_id,)).fetchone()
    user = conn.execute("SELECT full_name FROM users WHERE id = ?", (user_id,)).fetchone()

    equipment = []
    if profile:
        try:
            equipment = json.loads(profile.get("available_equipment") or "[]")
        except Exception:
            equipment = []

    user_context = {
        "name": user["full_name"] if user else fallback_name,
        "age": profile["age"] if profile else None,
        "gender": profile["gender"] if profile else None,
        "height_cm": profile["height_cm"] if profile else None,
        "weight_kg": profile["current_weight_kg"] if profile else None,
        "target_weight_kg": profile["target_weight_kg"] if profile else None,
        "bmi": profile["bmi"] if profile else None,
        "fitness_experience": profile["fitness_experience"] if profile else "Beginner",
        "exercise_duration": profile["exercise_duration"] if profile else None,
        "workout_location": profile["workout_location"] if profile else "Home",
        "workout_days": profile["workout_days_per_week"] if profile else 4,
        "workout_duration": profile["workout_duration"] if profile else None,
        "equipment": equipment,
        "medical_conditions": health["medical_conditions"] if health else "",
        "injuries": health["injuries"] if health else "",
        "joint_pain": health["joint_pain"] if health else "",
        "exercises_to_avoid": health["exercises_to_avoid"] if health else "",
        "primary_goal": goals["primary_goal"] if goals else "General Fitness",
        "secondary_goal": goals["secondary_goal"] if goals else None,
        "target_timeline": goals["target_timeline"] if goals else None,
    }
    return profile, goals, user_context

def _parse_date(val) -> datetime.date | None:
    if val is None:
        return None
    if isinstance(val, datetime.datetime):
        return val.date()
    if isinstance(val, datetime.date):
        return val
    text = str(val).strip()
    if not text:
        return None
    try:
        return datetime.date.fromisoformat(text[:10])
    except Exception:
        return None

@router.post("/generate")
async def generate_plan(request: Request, current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    enforce_rate_limit(request, "ai_generate", subject_id=user_id)
    conn = get_connection()
    try:
        profile, goals, user_context = _load_user_fitness_context(
            conn, user_id, fallback_name=current_user.get("full_name", "Athlete")
        )
    finally:
        conn.close()

    if not profile or not goals:
        raise HTTPException(status_code=400, detail="Please complete your profile and set your goals first")

    raw_plan = await generate_workout_plan(user_context)
    plan = validate_and_sanitize_plan(raw_plan, user_context)
    plan_id = str(uuid.uuid4())
    plan_name = plan.get("planName") or "My Workout Plan"

    conn = get_connection()
    try:
        with conn:
            conn.execute("UPDATE workout_plans SET is_active = 0 WHERE user_id = ?", (user_id,))
            conn.execute(
                "INSERT INTO workout_plans (id, user_id, plan_name, plan_data) VALUES (?,?,?,?)",
                (plan_id, user_id, plan_name, json.dumps(plan)),
            )

        log_activity(user_id, "WORKOUT_PLAN_GENERATED", "workout", f"Generated plan: {plan_name}", conn=conn)
        return {"plan": {"id": plan_id, **plan}}
    finally:
        conn.close()

@router.get("/active")
def get_active_plan(current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    conn = get_connection()
    try:
        plan_row = conn.execute(
            "SELECT * FROM workout_plans WHERE user_id = ? AND is_active = 1 ORDER BY created_at DESC LIMIT 1",
            (user_id,),
        ).fetchone()
        if not plan_row:
            return {"plan": None}

        plan_data = json.loads(plan_row["plan_data"])
        return {
            "plan": {
                "id": plan_row["id"],
                **plan_data,
                "created_at": plan_row["created_at"],
            }
        }
    finally:
        conn.close()

@router.get("/history")
def get_plan_history(current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    conn = get_connection()
    try:
        plans = conn.execute(
            "SELECT id, plan_name, is_active, created_at FROM workout_plans WHERE user_id = ? ORDER BY created_at DESC",
            (user_id,),
        ).fetchall()
        return {"plans": plans}
    finally:
        conn.close()

@router.post("/session/start")
def start_session(body: StartSessionRequest, current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    session_id = str(uuid.uuid4())
    started_at = _utc_now_iso()
    conn = get_connection()
    try:
        with conn:
            conn.execute(
                """INSERT INTO workout_sessions (id, user_id, plan_id, day_name, workout_name, started_at, status)
                   VALUES (?,?,?,?,?,?,?)""",
                (session_id, user_id, body.plan_id, body.day_name.strip(), body.workout_name.strip(), started_at, "in_progress"),
            )
        log_activity(user_id, "WORKOUT_STARTED", "workout", f"Started {body.day_name} ({body.workout_name})", conn=conn)
        return {"session_id": session_id, "started_at": started_at, "status": "in_progress"}
    finally:
        conn.close()

@router.post("/session/set")
def record_set(body: RecordSetRequest, current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    set_id = str(uuid.uuid4())
    is_skipped = bool(body.skipped)
    skipped_int = 1 if is_skipped else 0
    completed_int = 0 if is_skipped else 1
    reps_val = 0 if is_skipped else (0 if body.reps is None else int(body.reps))
    weight_val = None if is_skipped else (None if body.weight_kg is None else float(body.weight_kg))

    conn = get_connection()
    try:
        owned_session = conn.execute(
            "SELECT id, status FROM workout_sessions WHERE id = ? AND user_id = ?",
            (body.session_id, user_id),
        ).fetchone()
        if not owned_session:
            raise HTTPException(status_code=404, detail="Workout session not found")
        if owned_session.get("status") != "in_progress":
            raise HTTPException(
                status_code=409,
                detail="Cannot record sets for a session that is already completed or closed",
            )

        with conn:
            existing = conn.execute(
                """SELECT id, reps, weight_kg, completed, skipped
                   FROM completed_sets
                   WHERE session_id = ? AND exercise_name = ? AND set_number = ?""",
                (body.session_id, body.exercise_name, body.set_number),
            ).fetchone()

            conn.execute(
                """INSERT INTO completed_sets (id, session_id, exercise_name, set_number, reps, weight_kg, completed, skipped)
                   VALUES (?,?,?,?,?,?,?,?)
                   ON CONFLICT (session_id, exercise_name, set_number) DO UPDATE SET
                       reps = excluded.reps,
                       weight_kg = excluded.weight_kg,
                       completed = excluded.completed,
                       skipped = excluded.skipped""",
                (
                    set_id,
                    body.session_id,
                    body.exercise_name,
                    body.set_number,
                    reps_val,
                    weight_val,
                    completed_int,
                    skipped_int,
                ),
            )

            persisted = conn.execute(
                """SELECT id, session_id, exercise_name, set_number, reps, weight_kg, completed, skipped
                   FROM completed_sets
                   WHERE session_id = ? AND exercise_name = ? AND set_number = ?""",
                (body.session_id, body.exercise_name, body.set_number),
            ).fetchone()

        changed = (
            not existing
            or existing.get("reps") != reps_val
            or existing.get("weight_kg") != weight_val
            or existing.get("skipped") != skipped_int
        )
        if changed:
            weight_desc = f"{weight_val}kg" if weight_val is not None else "bodyweight/unweighted"
            log_activity(
                user_id,
                "WORKOUT_SET_LOGGED",
                "workout",
                f"{body.exercise_name} — Set {body.set_number} ({'Skipped' if is_skipped else f'{reps_val} reps @ {weight_desc}'})",
                conn=conn,
            )
        return {
            "message": "Set recorded",
            "idempotent": bool(existing),
            "set": persisted,
        }
    finally:
        conn.close()

@router.post("/session/complete")
def complete_session(body: CompleteSessionRequest, current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    completed_at = _utc_now_iso()
    duration_val = 0 if body.total_duration_minutes is None else int(body.total_duration_minutes)

    conn = get_connection()
    try:
        owned_session = conn.execute(
            "SELECT id, status, completed_at FROM workout_sessions WHERE id = ? AND user_id = ?",
            (body.session_id, user_id),
        ).fetchone()
        if not owned_session:
            raise HTTPException(status_code=404, detail="Workout session not found")
        if owned_session.get("status") == "completed":
            raise HTTPException(status_code=409, detail="Workout session is already completed")

        with conn:
            conn.execute(
                """UPDATE workout_sessions
                   SET status = 'completed', completed_at = ?, total_duration_minutes = ?
                   WHERE id = ? AND user_id = ?""",
                (completed_at, duration_val, body.session_id, user_id),
            )
        log_activity(user_id, "WORKOUT_COMPLETED", "workout", f"Completed workout ({duration_val} min)", conn=conn)
        return {
            "message": "Workout completed!",
            "session_id": body.session_id,
            "status": "completed",
            "completed_at": completed_at,
            "total_duration_minutes": duration_val,
        }
    finally:
        conn.close()

@router.get("/sessions")
def get_sessions(current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    conn = get_connection()
    try:
        sessions = conn.execute(
            "SELECT * FROM workout_sessions WHERE user_id = ? ORDER BY started_at DESC",
            (user_id,),
        ).fetchall()
        sets_counts = conn.execute(
            """SELECT cs.session_id, COUNT(*) as cnt 
               FROM completed_sets cs 
               JOIN workout_sessions ws ON cs.session_id = ws.id 
               WHERE ws.user_id = ? AND cs.completed = 1 
               GROUP BY cs.session_id""",
            (user_id,),
        ).fetchall()
        count_map = {r["session_id"]: r["cnt"] for r in sets_counts}
        for s in sessions:
            s["total_sets_completed"] = count_map.get(s["id"], 0)
        return {"sessions": sessions}
    finally:
        conn.close()

@router.get("/session/{session_id}")
def get_session_detail(session_id: str, current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    conn = get_connection()
    try:
        session = conn.execute(
            "SELECT * FROM workout_sessions WHERE id = ? AND user_id = ?",
            (session_id, user_id),
        ).fetchone()
        if not session:
            raise HTTPException(status_code=404, detail="Session not found")

        sets = conn.execute(
            "SELECT * FROM completed_sets WHERE session_id = ? ORDER BY exercise_name, set_number",
            (session_id,),
        ).fetchall()

        return {"session": session, "sets": sets}
    finally:
        conn.close()

@router.get("/stats")
def get_workout_stats(current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    conn = get_connection()
    try:
        completed_sessions = conn.execute(
            "SELECT started_at FROM workout_sessions WHERE user_id = ? AND status = 'completed' ORDER BY started_at DESC",
            (user_id,),
        ).fetchall()

        total = len(completed_sessions)
        today = datetime.datetime.now(datetime.timezone.utc).date()
        week_cutoff = today - datetime.timedelta(days=6)

        unique_dates = []
        seen_dates = set()
        this_week = 0

        for row in completed_sessions:
            d = _parse_date(row.get("started_at"))
            if d is None:
                continue
            if d >= week_cutoff:
                this_week += 1
            if d not in seen_dates:
                seen_dates.add(d)
                unique_dates.append(d)

        unique_dates.sort(reverse=True)

        recent = conn.execute(
            "SELECT * FROM workout_sessions WHERE user_id = ? ORDER BY started_at DESC LIMIT 1",
            (user_id,),
        ).fetchone()

        total_sets = conn.execute(
            """SELECT COUNT(*) as count FROM completed_sets cs 
               JOIN workout_sessions ws ON cs.session_id = ws.id 
               WHERE ws.user_id = ? AND cs.completed = 1""",
            (user_id,),
        ).fetchone()["count"]

        streak = 0
        if unique_dates:
            first_date = unique_dates[0]
            if (today - first_date).days <= 1:
                streak = 1
                current_chk = first_date
                for next_date in unique_dates[1:]:
                    if (current_chk - next_date).days == 1:
                        streak += 1
                        current_chk = next_date
                    else:
                        break

        return {
            "total_workouts": total,
            "this_week": this_week,
            "streak": streak,
            "recent_session": recent,
            "total_sets": total_sets,
        }
    finally:
        conn.close()


@router.get("/alternatives")
def get_exercise_alternatives(
    exercise_name: str | None = Query(default=None, max_length=150),
    exercise_id: str | None = Query(default=None, max_length=150),
    target_muscle: str = Query(default="", max_length=100),
    exclude: str = Query(default="", max_length=500),
    current_user: dict = Depends(get_current_user),
):
    lookup = (exercise_name or exercise_id or "").strip()
    if not lookup:
        raise HTTPException(status_code=400, detail="Provide either exercise_name or exercise_id")

    user_id = current_user["id"]
    exclude_set = {part.strip() for part in exclude.split(",") if part.strip()}

    conn = get_connection()
    try:
        _, _, user_context = _load_user_fitness_context(conn, user_id)
    finally:
        conn.close()

    return find_exercise_alternatives_with_reasons(
        lookup,
        user_context,
        target_muscle=target_muscle,
        exclude_names=exclude_set,
        limit=4,
    )


@router.post("/alternatives/substitute")
def substitute_exercise_in_plan(
    body: SubstituteExerciseRequest,
    current_user: dict = Depends(get_current_user),
):
    user_id = current_user["id"]
    conn = get_connection()
    try:
        _, _, user_context = _load_user_fitness_context(conn, user_id)

        allowed, reasons = evaluate_exercise_safety(body.replacement_exercise, user_context)
        if not allowed:
            raise HTTPException(
                status_code=400,
                detail=f"Selected replacement is incompatible with your profile constraints: {'; '.join(reasons)}",
            )

        if body.plan_id:
            plan_row = conn.execute(
                "SELECT * FROM workout_plans WHERE id = ? AND user_id = ?",
                (body.plan_id, user_id),
            ).fetchone()
        else:
            plan_row = conn.execute(
                "SELECT * FROM workout_plans WHERE user_id = ? AND is_active = 1 ORDER BY created_at DESC LIMIT 1",
                (user_id,),
            ).fetchone()

        if not plan_row:
            raise HTTPException(status_code=404, detail="Active workout plan not found")

        plan_data = json.loads(plan_row["plan_data"])
        target_day_norm = body.day_name.lower()
        target_orig_norm = normalize_exercise_name(body.original_exercise)
        alt_meta = get_exercise_metadata(body.replacement_exercise)

        replaced = False
        for day_obj in plan_data.get("schedule") or []:
            if str(day_obj.get("day") or "").strip().lower() != target_day_norm:
                continue
            for idx, ex in enumerate(day_obj.get("exercises") or []):
                if normalize_exercise_name(ex.get("name", "")) == target_orig_norm:
                    new_name = alt_meta.get("name") or body.replacement_exercise
                    sets_val = ex.get("sets") or 3
                    reps_val = ex.get("reps") or "10-12"
                    rest_val = ex.get("rest") or "60 sec"
                    day_obj["exercises"][idx] = {
                        **ex,
                        "name": new_name,
                        "muscle": alt_meta.get("muscle") or ex.get("muscle"),
                        "difficulty": alt_meta.get("difficulty") or ex.get("difficulty"),
                        "description": (
                            f"Target muscle: {alt_meta.get('muscle') or ex.get('muscle')}. "
                            f"{sets_val} sets of {reps_val} reps with {rest_val} rest between sets."
                        ),
                        "instructions": alt_meta.get("instructions") or ex.get("instructions") or [],
                        "mistakes": alt_meta.get("mistakes") or ex.get("mistakes") or [],
                        "video": get_exercise_video(new_name),
                        "substitutedFrom": ex.get("name"),
                    }
                    replaced = True
                    break
            if replaced:
                break

        if not replaced:
            raise HTTPException(
                status_code=404,
                detail=f"Exercise '{body.original_exercise}' not found on {body.day_name}",
            )

        updated_at = _utc_now_iso()
        with conn:
            conn.execute(
                "UPDATE workout_plans SET plan_data = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                (json.dumps(plan_data), updated_at, plan_row["id"], user_id),
            )

        new_ex_name = alt_meta.get("name") or body.replacement_exercise
        log_activity(
            user_id,
            "EXERCISE_SUBSTITUTED",
            "workout",
            f"Substituted {body.original_exercise} -> {new_ex_name} on {body.day_name}",
            conn=conn,
        )
        return {
            "message": f"Substituted {body.original_exercise} with {new_ex_name}.",
            "substituted": {
                "day": body.day_name,
                "from": body.original_exercise,
                "to": new_ex_name,
            },
            "plan": {
                "id": plan_row["id"],
                **plan_data,
                "created_at": plan_row.get("created_at"),
            },
        }
    finally:
        conn.close()


@router.get("/recommendations")
def get_workout_recommendations(current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    conn = get_connection()
    try:
        analysis = analyze_training_history(conn, user_id)
        recs = list_user_recommendations(conn, user_id, include_history=True)
        return {
            "completed_sessions_count": analysis["completed_sessions_count"],
            "overall_completion_rate": analysis["overall_completion_rate"],
            "recovery_observations": analysis["consecutive_overlap_warnings"],
            **recs,
        }
    finally:
        conn.close()


@router.post("/recommendations/generate")
async def generate_workout_recommendations(request: Request, current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    enforce_rate_limit(request, "ai_generate", subject_id=user_id)
    conn = get_connection()
    try:
        return await generate_and_persist_recommendations(
            conn, user_id, allow_ai_explanation=True
        )
    finally:
        conn.close()


@router.post("/recommendations/{rec_id}/decide")
def decide_workout_recommendation_route(
    rec_id: str,
    body: RecommendationDecisionRequest,
    current_user: dict = Depends(get_current_user),
):
    user_id = current_user["id"]
    conn = get_connection()
    try:
        res = decide_recommendation(conn, user_id, rec_id, body.decision)
        if res.get("error") == "not_found":
            raise HTTPException(status_code=404, detail="Recommendation not found")
        if res.get("error") == "already_decided":
            raise HTTPException(
                status_code=409,
                detail="Recommendation has already been resolved",
            )
        return res
    finally:
        conn.close()
