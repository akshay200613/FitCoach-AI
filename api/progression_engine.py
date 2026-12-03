from __future__ import annotations

import datetime
import json
import re
import uuid
from collections import defaultdict
from typing import Any

from ai_engine import call_gemini_api
from database import log_activity
from exercise_catalog import get_exercise_metadata
from exercise_videos import normalize_exercise_name


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def _parse_date_utc(val: Any) -> datetime.date | None:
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


def _parse_rep_target(reps_raw: Any) -> tuple[int, int, bool]:
    """
    Parse prescribed rep scheme like '8-12' or '10' into (min_reps, max_reps, is_timed).
    Returns (0, 0, True) for time/duration prescriptions such as '30 sec' or '15 minutes'.
    """
    if reps_raw is None:
        return 10, 12, False
    text = str(reps_raw).strip().lower()
    if not text:
        return 10, 12, False
    if any(unit in text for unit in ("sec", "min", "hour", "hr")):
        return 0, 0, True

    nums = [int(n) for n in re.findall(r"\b(\d+)\b", text)]
    if not nums:
        return 10, 12, False
    if len(nums) >= 2 and nums[0] <= nums[1]:
        return nums[0], nums[1], False
    return nums[0], nums[0], False


def _bump_rep_range(reps_raw: Any, min_r: int, max_r: int, delta: int = 2) -> str:
    text = str(reps_raw or "").strip()
    if "-" in text and min_r < max_r:
        new_min = min_r + 1
        new_max = min(max_r + delta, 25)
        suffix = " each" if "each" in text.lower() else ""
        return f"{new_min}-{new_max}{suffix}"
    new_val = min(max_r + delta, 25)
    suffix = " each" if "each" in text.lower() else ""
    return f"{new_val}{suffix}"


def _small_weight_increment(current_weight_kg: float, meta: dict[str, Any]) -> float:
    """Compute a conservative weight increase (~2.5-5% rounded cleanly)."""
    pattern = meta.get("movement_pattern") or ""
    muscle_group = meta.get("muscle_group") or ""
    is_compound_heavy = pattern in {"squat", "hinge", "horizontal_push", "horizontal_pull", "vertical_pull"} or muscle_group in {"legs", "back", "chest"}

    if current_weight_kg <= 0:
        return 2.5 if is_compound_heavy else 1.0

    # Keep increment within <= ~10% and typical 1.0-2.5 kg range
    raw_pct = current_weight_kg * 0.05
    if is_compound_heavy:
        inc = 2.5 if current_weight_kg >= 25.0 else 1.5
    else:
        inc = 2.0 if raw_pct >= 1.75 and current_weight_kg >= 20.0 else 1.0

    # Round final target cleanly to nearest 0.5 kg
    target = round((current_weight_kg + inc) * 2.0) / 2.0
    if target <= current_weight_kg:
        target = round((current_weight_kg + 0.5) * 2.0) / 2.0
    return target


def _deserialize_recommendation(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    for field in ("current_prescription", "suggested_prescription", "evidence"):
        raw = out.get(field)
        if isinstance(raw, str):
            try:
                out[field] = json.loads(raw)
            except Exception:
                out[field] = {}
    out["requires_approval"] = bool(out.get("requires_approval", 1))
    return out


def list_user_recommendations(conn, user_id: str, include_history: bool = True) -> dict[str, Any]:
    rows = conn.execute(
        """SELECT * FROM workout_recommendations
           WHERE user_id = ?
           ORDER BY CASE WHEN status = 'pending' THEN 0 ELSE 1 END, created_at DESC""",
        (user_id,),
    ).fetchall()
    parsed = [_deserialize_recommendation(r) for r in rows]
    pending = [r for r in parsed if r.get("status") == "pending"]
    history = [r for r in parsed if r.get("status") != "pending"] if include_history else []
    return {
        "pending": pending,
        "history": history,
        "all": parsed,
    }


def _extract_plan_exercises(plan_data: dict[str, Any]) -> list[tuple[str, dict[str, Any], list[str]]]:
    """Return list of (day_name, exercise_dict, target_muscles_for_day) for active plan days."""
    items: list[tuple[str, dict[str, Any], list[str]]] = []
    for day_obj in plan_data.get("schedule") or []:
        if day_obj.get("isRestDay"):
            continue
        day_name = str(day_obj.get("day") or "Workout Day")
        muscles_today: list[str] = []
        for ex in day_obj.get("exercises") or []:
            meta = get_exercise_metadata(ex.get("name", ""), fallback_muscle=ex.get("muscle", ""))
            mg = meta.get("muscle_group")
            if mg and mg not in muscles_today:
                muscles_today.append(mg)
        for ex in day_obj.get("exercises") or []:
            items.append((day_name, ex, muscles_today))
    return items


def analyze_training_history(conn, user_id: str) -> dict[str, Any]:
    """Build factual, non-diagnostic metrics from completed sessions, sets, plan, and measurements."""
    profile = conn.execute("SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone() or {}
    plan_row = conn.execute(
        "SELECT * FROM workout_plans WHERE user_id = ? AND is_active = 1 ORDER BY created_at DESC LIMIT 1",
        (user_id,),
    ).fetchone()
    plan_data = json.loads(plan_row["plan_data"]) if plan_row else None

    sessions = conn.execute(
        """SELECT id, plan_id, day_name, workout_name, started_at, completed_at, total_duration_minutes, status
           FROM workout_sessions
           WHERE user_id = ? AND status = 'completed'
           ORDER BY started_at ASC""",
        (user_id,),
    ).fetchall()

    all_sets = conn.execute(
        """SELECT cs.*, ws.started_at, ws.day_name, ws.status AS session_status
           FROM completed_sets cs
           JOIN workout_sessions ws ON cs.session_id = ws.id
           WHERE ws.user_id = ? AND ws.status = 'completed'
           ORDER BY ws.started_at ASC, cs.set_number ASC""",
        (user_id,),
    ).fetchall()

    measurements = conn.execute(
        "SELECT weight_kg, waist_cm, measured_at FROM progress_measurements WHERE user_id = ? ORDER BY measured_at ASC",
        (user_id,),
    ).fetchall()

    completed_sets_total = sum(1 for s in all_sets if int(s.get("completed") or 0) == 1)
    skipped_sets_total = sum(1 for s in all_sets if int(s.get("skipped") or 0) == 1)
    logged_total = completed_sets_total + skipped_sets_total
    overall_completion_rate = (
        round((completed_sets_total / logged_total) * 100.0, 1) if logged_total > 0 else None
    )

    # Check consecutive training days targeting same muscle group (last 14 days)
    today = datetime.datetime.now(datetime.timezone.utc).date()
    recent_cutoff = today - datetime.timedelta(days=13)
    date_muscles: dict[datetime.date, set[str]] = defaultdict(set)
    session_by_id = {s["id"]: s for s in sessions}

    for s in all_sets:
        if int(s.get("completed") or 0) != 1:
            continue
        sess = session_by_id.get(s["session_id"])
        d = _parse_date_utc(sess.get("started_at") if sess else s.get("started_at"))
        if not d or d < recent_cutoff:
            continue
        meta = get_exercise_metadata(s.get("exercise_name", ""))
        mg = meta.get("muscle_group")
        if mg and mg != "cardio":
            date_muscles[d].add(mg)

    consecutive_overlap_warnings: list[str] = []
    sorted_recent_dates = sorted(date_muscles.keys())
    for idx in range(1, len(sorted_recent_dates)):
        d_prev, d_curr = sorted_recent_dates[idx - 1], sorted_recent_dates[idx]
        if (d_curr - d_prev).days == 1:
            overlap = sorted(date_muscles[d_prev] & date_muscles[d_curr])
            if overlap:
                consecutive_overlap_warnings.append(
                    f"Consecutive sessions on {d_prev.isoformat()} and {d_curr.isoformat()} both trained {', '.join(overlap)}."
                )

    # Group sets per (normalized_exercise_name, session_id) chronologically
    sets_by_ex_session: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for s in all_sets:
        norm_ex = normalize_exercise_name(s.get("exercise_name", ""))
        if not norm_ex:
            continue
        sid = s["session_id"]
        if sid not in sets_by_ex_session[norm_ex]:
            sess = session_by_id.get(sid) or {}
            sets_by_ex_session[norm_ex][sid] = {
                "session_id": sid,
                "date": str(_parse_date_utc(sess.get("started_at")) or ""),
                "exercise_name": s.get("exercise_name"),
                "completed_sets": 0,
                "skipped_sets": 0,
                "reps_list": [],
                "reliable_weights": [],
                "missing_weight_sets": 0,
            }
        bucket = sets_by_ex_session[norm_ex][sid]
        if int(s.get("skipped") or 0) == 1:
            bucket["skipped_sets"] += 1
        elif int(s.get("completed") or 0) == 1:
            bucket["completed_sets"] += 1
            if s.get("reps") is not None:
                bucket["reps_list"].append(int(s["reps"]))
            w = s.get("weight_kg")
            # Missing weights are None; explicit 0 is kept distinct from missing
            if w is None:
                bucket["missing_weight_sets"] += 1
            else:
                bucket["reliable_weights"].append(float(w))

    # Weekly adherence window (last 14 days)
    target_days_per_week = int(profile.get("workout_days_per_week") or (plan_data or {}).get("daysPerWeek") or 4)
    recent_14d_sessions = [
        s for s in sessions
        if (_parse_date_utc(s.get("started_at")) or datetime.date.min) >= (today - datetime.timedelta(days=13))
    ]
    expected_14d = max(1, target_days_per_week * 2)
    consistency_ratio = round(min(1.5, len(recent_14d_sessions) / expected_14d), 2)

    return {
        "profile": profile,
        "plan_row": plan_row,
        "plan_data": plan_data,
        "sessions": sessions,
        "completed_sessions_count": len(sessions),
        "overall_completion_rate": overall_completion_rate,
        "recent_14d_sessions_count": len(recent_14d_sessions),
        "expected_14d_sessions": expected_14d,
        "consistency_ratio": consistency_ratio,
        "consecutive_overlap_warnings": consecutive_overlap_warnings,
        "sets_by_ex_session": sets_by_ex_session,
        "measurements": measurements,
    }


def generate_progression_candidates(analysis: dict[str, Any]) -> dict[str, Any]:
    """Apply strict, conservative deterministic progression & deload review rules."""
    plan_row = analysis.get("plan_row")
    plan_data = analysis.get("plan_data")
    completed_count = analysis.get("completed_sessions_count", 0)

    if not plan_row or not plan_data:
        return {
            "insufficient_data": True,
            "summary_message": "Create and save an active workout plan before adaptive progression can evaluate your workouts.",
            "candidates": [],
        }

    if completed_count < 2:
        return {
            "insufficient_data": True,
            "summary_message": (
                f"Only {completed_count} completed workout session is recorded so far. "
                "Complete at least 2 sessions with logged sets before progression changes are suggested."
            ),
            "candidates": [],
        }

    sets_by_ex_session = analysis["sets_by_ex_session"]
    overlap_warnings = analysis["consecutive_overlap_warnings"]
    overall_completion = analysis.get("overall_completion_rate")
    plan_id = plan_row["id"]

    increase_candidates: list[dict[str, Any]] = []
    review_candidates: list[dict[str, Any]] = []
    seen_plan_exercise_keys: set[tuple[str, str]] = set()

    for day_name, ex, _ in _extract_plan_exercises(plan_data):
        ex_name = str(ex.get("name") or "").strip()
        if not ex_name:
            continue
        norm_ex = normalize_exercise_name(ex_name)
        if (day_name, norm_ex) in seen_plan_exercise_keys:
            continue
        seen_plan_exercise_keys.add((day_name, norm_ex))

        ex_sessions_dict = sets_by_ex_session.get(norm_ex) or {}
        ordered_sessions = list(ex_sessions_dict.values())
        if len(ordered_sessions) < 2:
            continue

        prescribed_sets = int(ex.get("sets") or 3)
        prescribed_reps_raw = ex.get("reps") or "10-12"
        min_target_reps, max_target_reps, is_timed = _parse_rep_target(prescribed_reps_raw)
        if is_timed:
            continue

        recent_two = ordered_sessions[-2:]
        recent_three = ordered_sessions[-3:]
        meta = get_exercise_metadata(ex_name, fallback_muscle=ex.get("muscle", ""))

        session_summaries = []
        all_weights_positive = []
        low_completion_streak = 0
        solid_completion_streak = 0

        for rs in recent_three:
            total_logged = rs["completed_sets"] + rs["skipped_sets"]
            comp_rate = (
                (rs["completed_sets"] / max(total_logged, prescribed_sets))
                if total_logged > 0
                else 0.0
            )
            avg_reps = (sum(rs["reps_list"]) / len(rs["reps_list"])) if rs["reps_list"] else 0.0
            top_w = max(rs["reliable_weights"]) if rs["reliable_weights"] else None

            session_summaries.append(
                {
                    "date": rs["date"],
                    "completed_sets": rs["completed_sets"],
                    "skipped_sets": rs["skipped_sets"],
                    "avg_reps": round(avg_reps, 1),
                    "top_weight_kg": top_w,
                    "missing_weight_sets": rs["missing_weight_sets"],
                }
            )
            if top_w is not None and top_w > 0:
                all_weights_positive.append(top_w)

            if comp_rate < 0.7 or (avg_reps < max(1, min_target_reps - 1)):
                low_completion_streak += 1
            else:
                low_completion_streak = 0

            if comp_rate >= 1.0 and rs["skipped_sets"] == 0 and avg_reps >= min_target_reps:
                solid_completion_streak += 1
            else:
                solid_completion_streak = 0

        # Check multi-session decline in weight or average reps across last 2+ sessions
        rep_avgs = [
            (sum(rs["reps_list"]) / len(rs["reps_list"])) if rs["reps_list"] else 0.0
            for rs in recent_two
        ]
        rep_declining = len(rep_avgs) >= 2 and rep_avgs[-1] < rep_avgs[-2] and rep_avgs[-1] < min_target_reps

        if low_completion_streak >= 2 or (low_completion_streak >= 1 and rep_declining):
            ref_w = all_weights_positive[-1] if all_weights_positive else ex.get("targetWeightKg")
            suggested_sets = max(2, prescribed_sets - 1) if prescribed_sets >= 3 else prescribed_sets
            review_candidates.append(
                {
                    "plan_id": plan_id,
                    "day_name": day_name,
                    "exercise_name": ex_name,
                    "recommendation_type": "deload_review",
                    "current_prescription": {
                        "sets": prescribed_sets,
                        "reps": prescribed_reps_raw,
                        "rest": ex.get("rest") or "60 sec",
                        "reference_weight_kg": ref_w,
                    },
                    "suggested_prescription": {
                        "sets": suggested_sets,
                        "reps": prescribed_reps_raw,
                        "rest": ex.get("rest") or "60 sec",
                        "suggested_weight_kg": ref_w,
                    },
                    "reason": (
                        f"Recent logged sessions for {ex_name} show lower completion or fewer reps than target "
                        f"({prescribed_reps_raw}). Reviewing volume or holding load steady can help rebuild consistent quality reps."
                    ),
                    "evidence": {
                        "sessions_analyzed": len(recent_three),
                        "recent_sessions": session_summaries,
                        "recovery_notes": overlap_warnings[:2],
                    },
                    "confidence": "medium",
                    "priority_score": len(ordered_sessions),
                    "muscle_group": meta.get("muscle_group"),
                }
            )
            continue

        # Check readiness for conservative progression
        # Hold steady if overall recent completion is low or last session skipped sets
        if overall_completion is not None and overall_completion < 75.0:
            continue
        if solid_completion_streak < 2:
            continue

        last_two_weights = [
            max(rs["reliable_weights"]) if rs["reliable_weights"] else None
            for rs in recent_two
        ]
        last_two_avg_reps = [
            (sum(rs["reps_list"]) / len(rs["reps_list"])) if rs["reps_list"] else 0.0
            for rs in recent_two
        ]

        # Option A: Weighted load progression (only if positive weights were actually logged in last 2 sessions!)
        if all(w is not None and w > 0 for w in last_two_weights):
            baseline_weight = float(last_two_weights[-1])
            # Only step up if latest session didn't regress in weight vs previous session
            if baseline_weight >= float(last_two_weights[-2]):
                next_weight = _small_weight_increment(baseline_weight, meta)
                increase_candidates.append(
                    {
                        "plan_id": plan_id,
                        "day_name": day_name,
                        "exercise_name": ex_name,
                        "recommendation_type": "increase_weight",
                        "current_prescription": {
                            "sets": prescribed_sets,
                            "reps": prescribed_reps_raw,
                            "rest": ex.get("rest") or "60 sec",
                            "reference_weight_kg": baseline_weight,
                        },
                        "suggested_prescription": {
                            "sets": prescribed_sets,
                            "reps": prescribed_reps_raw,
                            "rest": ex.get("rest") or "60 sec",
                            "suggested_weight_kg": next_weight,
                        },
                        "reason": (
                            f"You completed all prescribed sets of {ex_name} across your last {solid_completion_streak} sessions "
                            f"at {baseline_weight:g} kg without skipped sets. A small increase to {next_weight:g} kg is ready for your review."
                        ),
                        "evidence": {
                            "sessions_analyzed": len(ordered_sessions),
                            "recent_sessions": session_summaries,
                            "recovery_notes": overlap_warnings[:2],
                        },
                        "confidence": "high" if solid_completion_streak >= 3 else "medium",
                        "priority_score": (solid_completion_streak * 10) + len(ordered_sessions),
                        "muscle_group": meta.get("muscle_group"),
                    }
                )
        # Option B: Rep progression for unweighted / bodyweight exercises where user consistently reaches top of target range
        elif all(avg_r >= max_target_reps for avg_r in last_two_avg_reps):
            # Only recommend rep progression when missing weight wasn't simply omitted on a weighted barbell/dumbbell movement unless already at max reps reliably
            next_reps = _bump_rep_range(prescribed_reps_raw, min_target_reps, max_target_reps, delta=2)
            if next_reps != str(prescribed_reps_raw).strip():
                increase_candidates.append(
                    {
                        "plan_id": plan_id,
                        "day_name": day_name,
                        "exercise_name": ex_name,
                        "recommendation_type": "increase_reps",
                        "current_prescription": {
                            "sets": prescribed_sets,
                            "reps": prescribed_reps_raw,
                            "rest": ex.get("rest") or "60 sec",
                            "reference_weight_kg": None,
                        },
                        "suggested_prescription": {
                            "sets": prescribed_sets,
                            "reps": next_reps,
                            "rest": ex.get("rest") or "60 sec",
                            "suggested_weight_kg": None,
                        },
                        "reason": (
                            f"You consistently reached {max_target_reps}+ reps across all prescribed sets of {ex_name} "
                            f"for {solid_completion_streak} sessions. Stepping the rep target up to {next_reps} offers gradual progression."
                        ),
                        "evidence": {
                            "sessions_analyzed": len(ordered_sessions),
                            "recent_sessions": session_summaries,
                            "recovery_notes": overlap_warnings[:2],
                        },
                        "confidence": "medium",
                        "priority_score": (solid_completion_streak * 8) + len(ordered_sessions),
                        "muscle_group": meta.get("muscle_group"),
                    }
                )

    # Never increase all exercises simultaneously: cap progression increases at <= 2 exercises per cycle,
    # preferring distinct muscle groups so stimulus stays balanced.
    increase_candidates.sort(key=lambda c: (-c["priority_score"], c["exercise_name"]))
    selected_increases: list[dict[str, Any]] = []
    used_groups: set[str] = set()
    for cand in increase_candidates:
        mg = cand.get("muscle_group") or ""
        if mg in used_groups and len(increase_candidates) > 2:
            continue
        selected_increases.append(cand)
        if mg:
            used_groups.add(mg)
        if len(selected_increases) >= 2:
            break
    if len(selected_increases) < 2:
        for cand in increase_candidates:
            if cand not in selected_increases:
                selected_increases.append(cand)
                if len(selected_increases) >= 2:
                    break

    combined = selected_increases + review_candidates[:2]
    for item in combined:
        item.pop("priority_score", None)
        item.pop("muscle_group", None)

    summary_message = ""
    if not combined:
        if overlap_warnings:
            summary_message = (
                "No load increases recommended yet. "
                + overlap_warnings[0]
                + " Maintain current targets and focus on clean completion with rest days between matching muscle groups."
            )
        else:
            summary_message = (
                "Current training prescriptions are well-matched to your recent logs. "
                "Keep completing prescribed sets consistently to unlock gradual progression suggestions."
            )

    return {
        "insufficient_data": False,
        "summary_message": summary_message,
        "recovery_observations": overlap_warnings,
        "candidates": combined,
    }


async def generate_and_persist_recommendations(
    conn,
    user_id: str,
    *,
    allow_ai_explanation: bool = True,
) -> dict[str, Any]:
    """Evaluate workout history deterministically, persist new pending recommendations, and return full status."""
    analysis = analyze_training_history(conn, user_id)
    result = generate_progression_candidates(analysis)
    candidates = result.get("candidates") or []

    existing_rows = conn.execute(
        """SELECT plan_id, day_name, exercise_name, recommendation_type, suggested_prescription, status
           FROM workout_recommendations
           WHERE user_id = ? AND status = 'pending'""",
        (user_id,),
    ).fetchall()
    existing_keys = {
        (
            r.get("plan_id"),
            str(r.get("day_name") or "").lower(),
            normalize_exercise_name(r.get("exercise_name") or ""),
            r.get("recommendation_type"),
            str(r.get("suggested_prescription") or ""),
        )
        for r in existing_rows
    }

    created_ids: list[str] = []
    for cand in candidates:
        sugg_json = json.dumps(cand["suggested_prescription"])
        dedup_key = (
            cand["plan_id"],
            cand["day_name"].lower(),
            normalize_exercise_name(cand["exercise_name"]),
            cand["recommendation_type"],
            sugg_json,
        )
        if dedup_key in existing_keys:
            continue

        ai_explanation = cand["reason"]
        if allow_ai_explanation:
            prompt = (
                "You are a concise strength coach explaining ONE already-decided workout adjustment. "
                "Do NOT change numbers, weights, sets, or reps, and never diagnose injuries or claim to measure recovery.\n"
                f"Exercise: {cand['exercise_name']} ({cand['day_name']})\n"
                f"Deterministic recommendation: {cand['reason']}\n"
                "Write 1-2 short supportive sentences summarizing why this small step helps steady progress."
            )
            ai_text = await call_gemini_api(
                prompt, json_mode=False, request_type="progression_explanation"
            )
            if ai_text and len(ai_text.strip()) <= 450:
                ai_explanation = ai_text.strip()

        rec_id = str(uuid.uuid4())
        with conn:
            conn.execute(
                """INSERT INTO workout_recommendations (
                       id, user_id, plan_id, day_name, exercise_name, recommendation_type,
                       current_prescription, suggested_prescription, reason, evidence,
                       confidence, status, requires_approval, ai_explanation, created_at
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    rec_id,
                    user_id,
                    cand["plan_id"],
                    cand["day_name"],
                    cand["exercise_name"],
                    cand["recommendation_type"],
                    json.dumps(cand["current_prescription"]),
                    sugg_json,
                    cand["reason"],
                    json.dumps(cand["evidence"]),
                    cand["confidence"],
                    "pending",
                    1,
                    ai_explanation,
                    _utc_now_iso(),
                ),
            )
        created_ids.append(rec_id)
        existing_keys.add(dedup_key)

    recs_bundle = list_user_recommendations(conn, user_id, include_history=True)
    return {
        "insufficient_data": result["insufficient_data"],
        "summary_message": result["summary_message"],
        "recovery_observations": result.get("recovery_observations") or [],
        "newly_created_count": len(created_ids),
        **recs_bundle,
    }


def decide_recommendation(
    conn,
    user_id: str,
    rec_id: str,
    decision: str,
) -> dict[str, Any]:
    """
    Record explicit user approval ('accept', 'reject', or 'keep') for a pending recommendation.
    Active workout plans are ONLY modified when decision == 'accept'.
    """
    dec_norm = decision.strip().lower()
    status_map = {
        "accept": "accepted",
        "reject": "rejected",
        "keep": "kept",
    }
    if dec_norm not in status_map:
        raise ValueError("Decision must be one of: accept, reject, keep")

    row = conn.execute(
        "SELECT * FROM workout_recommendations WHERE id = ? AND user_id = ?",
        (rec_id, user_id),
    ).fetchone()
    if not row:
        return {"error": "not_found"}

    if row.get("status") != "pending":
        return {"error": "already_decided", "recommendation": _deserialize_recommendation(row)}

    new_status = status_map[dec_norm]
    decided_at = _utc_now_iso()
    rec = _deserialize_recommendation(row)
    updated_plan = None

    with conn:
        conn.execute(
            """UPDATE workout_recommendations
               SET status = ?, decided_at = ?
               WHERE id = ? AND user_id = ?""",
            (new_status, decided_at, rec_id, user_id),
        )

        if new_status == "accepted":
            plan_row = conn.execute(
                "SELECT * FROM workout_plans WHERE id = ? AND user_id = ?",
                (row.get("plan_id"), user_id),
            ).fetchone()
            if not plan_row:
                plan_row = conn.execute(
                    "SELECT * FROM workout_plans WHERE user_id = ? AND is_active = 1 ORDER BY created_at DESC LIMIT 1",
                    (user_id,),
                ).fetchone()
            if plan_row:
                plan_data = json.loads(plan_row["plan_data"])
                suggested = rec["suggested_prescription"] or {}
                target_day = str(rec.get("day_name") or "").strip().lower()
                target_ex = normalize_exercise_name(rec.get("exercise_name") or "")
                modified = False

                for day_obj in plan_data.get("schedule") or []:
                    if str(day_obj.get("day") or "").strip().lower() != target_day:
                        continue
                    for ex in day_obj.get("exercises") or []:
                        if normalize_exercise_name(ex.get("name", "")) == target_ex:
                            if suggested.get("sets") is not None:
                                ex["sets"] = int(suggested["sets"])
                            if suggested.get("reps"):
                                ex["reps"] = str(suggested["reps"])
                            if suggested.get("rest"):
                                ex["rest"] = str(suggested["rest"])
                            if suggested.get("suggested_weight_kg") is not None:
                                ex["targetWeightKg"] = float(suggested["suggested_weight_kg"])
                            ex["progressionAppliedAt"] = decided_at
                            ex["lastProgressionReason"] = rec.get("reason")
                            ex["description"] = (
                                f"Target muscle: {ex.get('muscle', '')}. {ex.get('sets')} sets of {ex.get('reps')} reps "
                                f"with {ex.get('rest', '60 sec')} rest between sets."
                                + (
                                    f" Suggested target weight: {ex['targetWeightKg']:g} kg."
                                    if ex.get("targetWeightKg") is not None
                                    else ""
                                )
                            )
                            modified = True
                            break
                    if modified:
                        break

                if modified:
                    conn.execute(
                        "UPDATE workout_plans SET plan_data = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                        (json.dumps(plan_data), decided_at, plan_row["id"], user_id),
                    )
                    updated_plan = {
                        "id": plan_row["id"],
                        **plan_data,
                        "created_at": plan_row.get("created_at"),
                    }

    action_code = {
        "accepted": "PROGRESSION_ACCEPTED",
        "rejected": "PROGRESSION_REJECTED",
        "kept": "PROGRESSION_KEPT",
    }[new_status]
    log_activity(
        user_id,
        action_code,
        "workout",
        f"{rec.get('exercise_name')} ({rec.get('day_name')}): {new_status}",
        conn=conn,
    )

    updated_row = conn.execute(
        "SELECT * FROM workout_recommendations WHERE id = ? AND user_id = ?",
        (rec_id, user_id),
    ).fetchone()
    return {
        "recommendation": _deserialize_recommendation(updated_row),
        "plan": updated_plan,
        "status": new_status,
    }
