from __future__ import annotations
import uuid
import datetime
from collections import Counter, defaultdict
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator
from database import get_connection, log_activity
from auth import get_current_user
from exercise_videos import normalize_exercise_name

router = APIRouter(prefix="/progress", tags=["progress"])


def _reject_bool(v):
    if isinstance(v, bool):
        raise ValueError("Measurement value cannot be a boolean")
    return v


class MeasurementRequest(BaseModel):
    weight_kg: float | None = Field(default=None, gt=0, le=500)
    waist_cm: float | None = Field(default=None, gt=0, le=300)
    chest_cm: float | None = Field(default=None, gt=0, le=300)
    arm_cm: float | None = Field(default=None, gt=0, le=150)
    thigh_cm: float | None = Field(default=None, gt=0, le=200)
    hip_cm: float | None = Field(default=None, gt=0, le=300)
    notes: str | None = Field(default="", max_length=1000)

    @field_validator("weight_kg", "waist_cm", "chest_cm", "arm_cm", "thigh_cm", "hip_cm", mode="before")
    @classmethod
    def check_not_bool(cls, v):
        return _reject_bool(v)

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

def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


@router.post("")
def add_measurement(body: MeasurementRequest, current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    m_id = str(uuid.uuid4())
    measured_at = _utc_now_iso()
    conn = get_connection()
    try:
        with conn:
            conn.execute(
                """INSERT INTO progress_measurements 
                   (id, user_id, weight_kg, waist_cm, chest_cm, arm_cm, thigh_cm, hip_cm, notes, measured_at) 
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (m_id, user_id, body.weight_kg, body.waist_cm, body.chest_cm, body.arm_cm, body.thigh_cm, body.hip_cm, body.notes or "", measured_at),
            )

            if body.weight_kg:
                profile = conn.execute("SELECT height_cm FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
                if profile and profile["height_cm"]:
                    h_m = float(profile["height_cm"]) / 100.0
                    bmi = round(body.weight_kg / (h_m * h_m), 1)
                    conn.execute(
                        "UPDATE user_profiles SET current_weight_kg = ?, bmi = ?, updated_at = ? WHERE user_id = ?",
                        (body.weight_kg, bmi, measured_at, user_id),
                    )

        log_activity(user_id, "MEASUREMENT_ADDED", "progress", f"Logged measurements (weight: {body.weight_kg or '-'} kg)", conn=conn)
        return {"message": "Measurement recorded", "id": m_id, "measured_at": measured_at}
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

def _build_progress_analytics(conn, user_id: str) -> dict:
    profile = conn.execute("SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
    goals = conn.execute("SELECT * FROM fitness_goals WHERE user_id = ?", (user_id,)).fetchone()
    measurements = conn.execute(
        "SELECT * FROM progress_measurements WHERE user_id = ? ORDER BY measured_at ASC",
        (user_id,),
    ).fetchall()
    first = measurements[0] if measurements else None
    latest = measurements[-1] if measurements else None

    completed = conn.execute(
        "SELECT id, day_name, workout_name, started_at, completed_at, total_duration_minutes FROM workout_sessions WHERE user_id = ? AND status = 'completed' ORDER BY started_at ASC",
        (user_id,),
    ).fetchall()

    all_sets = conn.execute(
        """SELECT cs.session_id, cs.exercise_name, cs.set_number, cs.reps, cs.weight_kg, cs.completed, cs.skipped, ws.started_at
           FROM completed_sets cs
           JOIN workout_sessions ws ON cs.session_id = ws.id
           WHERE ws.user_id = ? AND ws.status = 'completed'
           ORDER BY ws.started_at ASC, cs.set_number ASC""",
        (user_id,),
    ).fetchall()

    today = datetime.datetime.now(datetime.timezone.utc).date()
    month_cutoff = today - datetime.timedelta(days=29)
    four_weeks_cutoff = today - datetime.timedelta(days=27)
    two_weeks_cutoff = today - datetime.timedelta(days=13)

    this_month = 0
    recent_14d_count = 0
    recent_28d_count = 0
    daily_counts = Counter()
    session_dates: list[datetime.date] = []
    session_date_by_id: dict[str, datetime.date | None] = {}

    for row in completed:
        d = _parse_date(row.get("started_at"))
        session_date_by_id[row["id"]] = d
        if d is None:
            continue
        session_dates.append(d)
        if d >= month_cutoff:
            this_month += 1
        if d >= two_weeks_cutoff:
            recent_14d_count += 1
        if d >= four_weeks_cutoff:
            recent_28d_count += 1
            daily_counts[d.isoformat()] += 1

    weekly = [{"day": day, "workouts": count} for day, count in sorted(daily_counts.items())]

    # 1. Body-weight trend (measured only)
    weight_entries = [
        (m.get("measured_at"), float(m["weight_kg"]))
        for m in measurements
        if m.get("weight_kg") is not None
    ]
    weight_trend = {
        "sufficient_history": len(weight_entries) >= 2,
        "entries_count": len(weight_entries),
        "data_type": "measured",
    }
    if len(weight_entries) >= 2:
        start_at, start_w = weight_entries[0]
        end_at, end_w = weight_entries[-1]
        d_start = _parse_date(start_at)
        d_end = _parse_date(end_at)
        period_days = (d_end - d_start).days if d_start and d_end else None
        delta_w = round(end_w - start_w, 2)
        direction = "decreasing" if delta_w <= -0.2 else ("increasing" if delta_w >= 0.2 else "stable")
        weight_trend.update(
            {
                "start_weight_kg": round(start_w, 2),
                "latest_weight_kg": round(end_w, 2),
                "delta_kg": delta_w,
                "direction": direction,
                "start_date": d_start.isoformat() if d_start else None,
                "end_date": d_end.isoformat() if d_end else None,
                "period_days": period_days,
            }
        )
    elif len(weight_entries) == 1:
        d_only = _parse_date(weight_entries[0][0])
        weight_trend.update(
            {
                "latest_weight_kg": round(weight_entries[0][1], 2),
                "end_date": d_only.isoformat() if d_only else None,
            }
        )

    # 2. Body-circumference measurement trends (>= 2 entries per metric)
    measurement_trends = {}
    for col, label in (
        ("waist_cm", "Waist"),
        ("chest_cm", "Chest"),
        ("arm_cm", "Arm"),
        ("thigh_cm", "Thigh"),
        ("hip_cm", "Hip"),
    ):
        pts = [(m.get("measured_at"), float(m[col])) for m in measurements if m.get(col) is not None]
        if len(pts) >= 2:
            d0, d1 = _parse_date(pts[0][0]), _parse_date(pts[-1][0])
            measurement_trends[col] = {
                "label": label,
                "start": round(pts[0][1], 2),
                "latest": round(pts[-1][1], 2),
                "delta": round(pts[-1][1] - pts[0][1], 2),
                "entries": len(pts),
                "start_date": d0.isoformat() if d0 else None,
                "end_date": d1.isoformat() if d1 else None,
                "data_type": "measured",
            }

    # 3. Workout consistency & missed workout pattern
    target_days = int((profile or {}).get("workout_days_per_week") or 4)
    expected_28d = max(1, target_days * 4)
    sorted_unique_days = sorted(set(session_dates))
    max_gap_days = None
    if len(sorted_unique_days) >= 2:
        gaps = [
            (sorted_unique_days[i] - sorted_unique_days[i - 1]).days
            for i in range(1, len(sorted_unique_days))
        ]
        max_gap_days = max(gaps)

    span_days = (today - sorted_unique_days[0]).days + 1 if sorted_unique_days else 0
    consistency_sufficient = len(completed) >= 2 and span_days >= 7
    consistency = {
        "sufficient_history": consistency_sufficient,
        "target_per_week": target_days,
        "completed_last_14d": recent_14d_count,
        "completed_last_28d": recent_28d_count,
        "expected_last_28d": expected_28d,
        "adherence_28d_pct": (
            round(min(100.0, (recent_28d_count / expected_28d) * 100.0), 1)
            if consistency_sufficient
            else None
        ),
        "longest_gap_days": max_gap_days,
        "period_days": min(28, span_days) if span_days else 0,
        "data_type": "measured" if consistency_sufficient else "insufficient_history",
    }

    # 4. Weekly volume & exercise trends (excluding missing weights strictly!)
    weekly_buckets = []
    for w_idx in range(4):
        start_offset = (3 - w_idx) * 7 + 6
        end_offset = (3 - w_idx) * 7
        w_start = today - datetime.timedelta(days=start_offset)
        w_end = today - datetime.timedelta(days=end_offset)
        weekly_buckets.append(
            {
                "week": f"Week {w_idx + 1}",
                "range": f"{w_start.isoformat()} to {w_end.isoformat()}",
                "start": w_start,
                "end": w_end,
                "volume_kg": 0.0,
                "weighted_sets": 0,
                "unweighted_sets": 0,
                "workouts": 0,
            }
        )

    for d in session_dates:
        for b in weekly_buckets:
            if b["start"] <= d <= b["end"]:
                b["workouts"] += 1
                break

    ex_history: dict[str, dict[str, dict]] = defaultdict(dict)
    for s in all_sets:
        if int(s.get("completed") or 0) != 1 or int(s.get("skipped") or 0) == 1:
            continue
        d = session_date_by_id.get(s["session_id"]) or _parse_date(s.get("started_at"))
        reps = int(s["reps"]) if s.get("reps") is not None else 0
        weight = s.get("weight_kg")  # None means missing weight; do NOT treat as 0

        if d is not None:
            for b in weekly_buckets:
                if b["start"] <= d <= b["end"]:
                    if weight is not None and float(weight) > 0:
                        b["volume_kg"] += float(weight) * max(0, reps)
                        b["weighted_sets"] += 1
                    else:
                        b["unweighted_sets"] += 1
                    break

        ex_name = str(s.get("exercise_name") or "").strip()
        norm_ex = normalize_exercise_name(ex_name)
        if not norm_ex or weight is None or float(weight) <= 0:
            continue
        sid = s["session_id"]
        if sid not in ex_history[norm_ex]:
            ex_history[norm_ex][sid] = {
                "name": ex_name,
                "date": d.isoformat() if d else "",
                "weights": [],
                "best_set": (float(weight), reps),
            }
        entry = ex_history[norm_ex][sid]
        fw = float(weight)
        entry["weights"].append(fw)
        if fw > entry["best_set"][0] or (fw == entry["best_set"][0] and reps > entry["best_set"][1]):
            entry["best_set"] = (fw, reps)

    weekly_volume = [
        {
            "week": b["week"],
            "range": b["range"],
            "volume_kg": round(b["volume_kg"], 1),
            "weighted_sets": b["weighted_sets"],
            "unweighted_sets": b["unweighted_sets"],
            "workouts": b["workouts"],
        }
        for b in weekly_buckets
    ]

    exercise_trends = []
    personal_records = []
    for _, sess_map in ex_history.items():
        sess_list = list(sess_map.values())
        if not sess_list:
            continue
        display_name = sess_list[-1]["name"]
        best_session = max(sess_list, key=lambda x: (x["best_set"][0], x["best_set"][1]))
        if len(sess_list) >= 2:
            first_top = max(sess_list[0]["weights"])
            latest_top = max(sess_list[-1]["weights"])
            exercise_trends.append(
                {
                    "exercise": display_name,
                    "sessions": len(sess_list),
                    "first_top_weight_kg": round(first_top, 1),
                    "latest_top_weight_kg": round(latest_top, 1),
                    "delta_kg": round(latest_top - first_top, 1),
                    "start_date": sess_list[0]["date"],
                    "end_date": sess_list[-1]["date"],
                }
            )
            personal_records.append(
                {
                    "exercise": display_name,
                    "best_weight_kg": round(best_session["best_set"][0], 1),
                    "reps": best_session["best_set"][1],
                    "achieved_on": best_session["date"],
                    "sessions_logged": len(sess_list),
                }
            )

    personal_records.sort(key=lambda r: (-r["best_weight_kg"], r["exercise"]))
    exercise_trends.sort(key=lambda t: (-t["sessions"], t["exercise"]))

    # 5. Goal progress
    curr_w = (latest or {}).get("weight_kg") or (profile or {}).get("current_weight_kg")
    target_w = (profile or {}).get("target_weight_kg")
    goal_progress = {
        "primary_goal": (goals or {}).get("primary_goal"),
        "target_weight_kg": target_w,
        "current_weight_kg": curr_w,
        "current_weight_source": "measured" if (latest and latest.get("weight_kg") is not None) else "onboarding_reported",
        "remaining_kg": round(abs(float(curr_w) - float(target_w)), 1) if (curr_w is not None and target_w is not None) else None,
    }

    # 6. Grounded narrative insights
    insights = []
    if weight_trend["sufficient_history"]:
        insights.append(
            {
                "id": "weight_trend",
                "title": "Measured Body-Weight Trend",
                "metric_label": f"{weight_trend['delta_kg']:+g} kg",
                "detail": (
                    f"Moved from {weight_trend['start_weight_kg']} kg to {weight_trend['latest_weight_kg']} kg "
                    f"({weight_trend['direction']}) across {weight_trend['entries_count']} logs."
                ),
                "period": f"{weight_trend['start_date']} to {weight_trend['end_date']}",
                "data_type": "measured",
            }
        )
    else:
        insights.append(
            {
                "id": "weight_trend",
                "title": "Measured Body-Weight Trend",
                "metric_label": "Needs 2+ logs",
                "detail": "Log at least 2 body-weight measurements to evaluate weight trends without guesswork.",
                "period": "Insufficient history",
                "data_type": "insufficient_history",
            }
        )

    if consistency_sufficient:
        gap_note = f" Longest gap: {max_gap_days} days." if max_gap_days and max_gap_days >= 4 else ""
        insights.append(
            {
                "id": "consistency",
                "title": "Workout Consistency (Last 28 Days)",
                "metric_label": f"{consistency['adherence_28d_pct']}%",
                "detail": (
                    f"Completed {recent_28d_count} of {expected_28d} planned workouts "
                    f"({target_days}/week target).{gap_note}"
                ),
                "period": f"{four_weeks_cutoff.isoformat()} to {today.isoformat()}",
                "data_type": "measured",
            }
        )
    else:
        insights.append(
            {
                "id": "consistency",
                "title": "Workout Consistency",
                "metric_label": f"{len(completed)} session(s)",
                "detail": "Adherence percentages unlock after at least 2 completed workouts spanning 7+ days.",
                "period": "Insufficient history",
                "data_type": "insufficient_history",
            }
        )

    if personal_records:
        top_pr = personal_records[0]
        insights.append(
            {
                "id": "strength_pr",
                "title": "Strength Benchmark",
                "metric_label": f"{top_pr['best_weight_kg']:g} kg",
                "detail": f"Best logged set on {top_pr['exercise']}: {top_pr['best_weight_kg']:g} kg × {top_pr['reps']} reps.",
                "period": f"Recorded {top_pr['achieved_on']}",
                "data_type": "measured",
            }
        )
    else:
        insights.append(
            {
                "id": "strength_pr",
                "title": "Strength & Volume Trends",
                "metric_label": "No weighted history",
                "detail": "Log weights on at least 2 sessions per exercise to track strength personal records and volume trends.",
                "period": "Insufficient history",
                "data_type": "insufficient_history",
            }
        )

    return {
        "profile": profile,
        "initial": first,
        "current": latest,
        "workouts_this_month": this_month,
        "total_workouts": len(completed),
        "weekly_completion": weekly,
        "analytics": {
            "weight_trend": weight_trend,
            "measurement_trends": measurement_trends,
            "consistency": consistency,
            "weekly_volume": weekly_volume,
            "exercise_trends": exercise_trends[:8],
            "personal_records": personal_records[:8],
            "goal_progress": goal_progress,
            "insights": insights,
        },
    }


@router.get("/summary")
def get_progress_summary(current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    conn = get_connection()
    try:
        return _build_progress_analytics(conn, user_id)
    finally:
        conn.close()


@router.get("/insights")
def get_progress_insights(current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    conn = get_connection()
    try:
        data = _build_progress_analytics(conn, user_id)
        return data["analytics"]
    finally:
        conn.close()

@router.delete("/{measurement_id}")
def delete_measurement(measurement_id: str, current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    conn = get_connection()
    try:
        with conn:
            conn.execute("DELETE FROM progress_measurements WHERE id = ? AND user_id = ?", (measurement_id, user_id))
        log_activity(user_id, "MEASUREMENT_DELETED", "progress", f"Deleted measurement {measurement_id}", conn=conn)
        return {"message": "Measurement deleted"}
    finally:
        conn.close()
