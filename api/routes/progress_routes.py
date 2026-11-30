from __future__ import annotations
import uuid
import datetime
from collections import Counter
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from database import get_connection, log_activity
from auth import get_current_user

router = APIRouter(prefix="/progress", tags=["progress"])

class MeasurementRequest(BaseModel):
    weight_kg: float | None = None
    waist_cm: float | None = None
    chest_cm: float | None = None
    arm_cm: float | None = None
    thigh_cm: float | None = None
    hip_cm: float | None = None
    notes: str | None = ""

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

@router.post("")
def add_measurement(body: MeasurementRequest, current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    m_id = str(uuid.uuid4())
    conn = get_connection()
    try:
        with conn:
            conn.execute(
                """INSERT INTO progress_measurements 
                   (id, user_id, weight_kg, waist_cm, chest_cm, arm_cm, thigh_cm, hip_cm, notes) 
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (m_id, user_id, body.weight_kg, body.waist_cm, body.chest_cm, body.arm_cm, body.thigh_cm, body.hip_cm, body.notes or ""),
            )

            if body.weight_kg:
                profile = conn.execute("SELECT height_cm FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
                if profile and profile["height_cm"]:
                    h_m = float(profile["height_cm"]) / 100.0
                    bmi = round(body.weight_kg / (h_m * h_m), 1)
                    conn.execute(
                        "UPDATE user_profiles SET current_weight_kg = ?, bmi = ?, updated_at = CURRENT_TIMESTAMP WHERE user_id = ?",
                        (body.weight_kg, bmi, user_id),
                    )

        log_activity(user_id, "MEASUREMENT_ADDED", "progress", f"Logged measurements (weight: {body.weight_kg or '-'} kg)")
        return {"message": "Measurement recorded"}
    finally:
        conn.close()

@router.get("")
def get_measurements(current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM progress_measurements WHERE user_id = ? ORDER BY measured_at ASC",
            (user_id,),
        ).fetchall()
        return {"measurements": rows}
    finally:
        conn.close()

@router.get("/summary")
def get_progress_summary(current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    conn = get_connection()
    try:
        profile = conn.execute("SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
        first = conn.execute("SELECT * FROM progress_measurements WHERE user_id = ? ORDER BY measured_at ASC LIMIT 1", (user_id,)).fetchone()
        latest = conn.execute("SELECT * FROM progress_measurements WHERE user_id = ? ORDER BY measured_at DESC LIMIT 1", (user_id,)).fetchone()

        completed = conn.execute(
            "SELECT started_at FROM workout_sessions WHERE user_id = ? AND status = 'completed' ORDER BY started_at ASC",
            (user_id,),
        ).fetchall()

        today = datetime.date.today()
        month_cutoff = today - datetime.timedelta(days=30)
        four_weeks_cutoff = today - datetime.timedelta(days=28)

        this_month = 0
        daily_counts = Counter()

        for row in completed:
            d = _parse_date(row.get("started_at"))
            if d is None:
                continue
            if d >= month_cutoff:
                this_month += 1
            if d >= four_weeks_cutoff:
                daily_counts[d.isoformat()] += 1

        weekly = [{"day": day, "workouts": count} for day, count in sorted(daily_counts.items())]

        return {
            "profile": profile,
            "initial": first,
            "current": latest,
            "workouts_this_month": this_month,
            "total_workouts": len(completed),
            "weekly_completion": weekly,
        }
    finally:
        conn.close()

@router.delete("/{measurement_id}")
def delete_measurement(measurement_id: str, current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    conn = get_connection()
    try:
        with conn:
            conn.execute("DELETE FROM progress_measurements WHERE id = ? AND user_id = ?", (measurement_id, user_id))
        log_activity(user_id, "MEASUREMENT_DELETED", "progress", f"Deleted measurement {measurement_id}")
        return {"message": "Measurement deleted"}
    finally:
        conn.close()
