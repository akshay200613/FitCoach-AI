from __future__ import annotations

import datetime
import re
from typing import Any, Literal
from pydantic import BaseModel, Field, field_validator, model_validator

from exercise_catalog import (
    EXERCISE_CATALOG,
    build_safety_guidance_notes,
    evaluate_exercise_safety,
    find_safe_alternatives,
    get_exercise_metadata,
)
from exercise_videos import get_exercise_video, normalize_exercise_name

VALID_DAYS = {
    "monday": "Monday",
    "tuesday": "Tuesday",
    "wednesday": "Wednesday",
    "thursday": "Thursday",
    "friday": "Friday",
    "saturday": "Saturday",
    "sunday": "Sunday",
}


class PlanValidationError(ValueError):
    """Raised when a generated workout plan fails structural or bounds validation."""


class ExerciseVideoSchema(BaseModel):
    videoId: str | None = None
    url: str = ""
    channel: str = "FitCoach AI"


class WarmUpCoolDownSchema(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    description: str = Field(default="", max_length=300)
    duration: str = Field(default="5-10 minutes", max_length=60)
    exercises: list[str] = Field(default_factory=list, max_length=20)


class ExerciseItemSchema(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    order: int = Field(default=1, ge=1, le=30)
    sets: int = Field(..., ge=1, le=10)
    reps: str = Field(..., min_length=1, max_length=60)
    rest: str = Field(default="60 sec", min_length=1, max_length=40)
    difficulty: Literal["Beginner", "Intermediate", "Advanced"] = "Beginner"
    muscle: str = Field(default="Full Body", min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)
    instructions: list[str] = Field(default_factory=list, max_length=12)
    mistakes: list[str] = Field(default_factory=list, max_length=12)
    video: ExerciseVideoSchema = Field(default_factory=ExerciseVideoSchema)

    @field_validator("sets", "order", mode="before")
    @classmethod
    def validate_int_not_bool(cls, v):
        if isinstance(v, bool):
            raise ValueError("Integer value cannot be boolean")
        if isinstance(v, float) and not v.is_integer():
            raise ValueError("Sets/order must be whole integers")
        return int(v)

    @field_validator("reps", mode="before")
    @classmethod
    def validate_reps(cls, v) -> str:
        if isinstance(v, bool):
            raise ValueError("Reps cannot be a boolean")
        if isinstance(v, (int, float)):
            num = int(v)
            if num < 1 or num > 200:
                raise ValueError("Reps must be between 1 and 200")
            return str(num)
        if not isinstance(v, str):
            raise ValueError("Reps must be a string or integer")
        text = v.strip()
        if not text:
            raise ValueError("Reps cannot be empty")
        if text.startswith("-") or re.search(r"(?:^|\s)-\d+", text):
            raise ValueError("Reps cannot be negative")
        nums = [int(n) for n in re.findall(r"\d+", text)]
        if not nums:
            raise ValueError("Reps must include a valid numeric target")
        low = text.lower()
        is_time = any(u in low for u in ("sec", "min", "s ", "m "))
        max_allowed = 600 if is_time else 200
        if any(n <= 0 or n > max_allowed for n in nums):
            raise ValueError(f"Repetition/duration values must be between 1 and {max_allowed}")
        return text

    @field_validator("rest", mode="before")
    @classmethod
    def validate_rest(cls, v) -> str:
        if v is None:
            return "60 sec"
        if isinstance(v, bool):
            raise ValueError("Rest duration cannot be boolean")
        if isinstance(v, (int, float)):
            sec = int(v)
            if sec < 0 or sec > 600:
                raise ValueError("Rest seconds must be between 0 and 600")
            return f"{sec} sec" if sec > 0 else "N/A"
        if not isinstance(v, str):
            raise ValueError("Rest duration must be a string")
        text = v.strip()
        if not text:
            return "60 sec"
        if text.lower() in ("n/a", "none", "0", "no rest"):
            return "N/A"
        if text.startswith("-") or re.search(r"(?:^|\s)-\d+", text):
            raise ValueError("Rest duration cannot be negative")
        nums = [int(n) for n in re.findall(r"\d+", text)]
        if nums:
            is_min = "min" in text.lower()
            limit = 10 if is_min else 600
            if any(n < 0 or n > limit for n in nums):
                raise ValueError("Rest duration is out of valid bounds")
        return text

    @field_validator("difficulty", mode="before")
    @classmethod
    def normalize_difficulty(cls, v) -> str:
        text = str(v or "Beginner").strip().lower()
        if text.startswith("inter"):
            return "Intermediate"
        if text.startswith("adv"):
            return "Advanced"
        return "Beginner"

    @field_validator("instructions", "mistakes", mode="before")
    @classmethod
    def sanitize_str_list(cls, v) -> list[str]:
        if v is None:
            return []
        if not isinstance(v, list):
            raise ValueError("Expected a list of strings")
        cleaned = []
        for item in v[:12]:
            if isinstance(item, str) and item.strip():
                cleaned.append(item.strip()[:300])
        return cleaned


class WorkoutDaySchema(BaseModel):
    day: str = Field(..., min_length=3, max_length=20)
    focus: str = Field(..., min_length=1, max_length=120)
    isRestDay: bool = False
    estimatedDuration: str | None = Field(default=None, max_length=60)
    warmUp: WarmUpCoolDownSchema | None = None
    coolDown: WarmUpCoolDownSchema | None = None
    exercises: list[ExerciseItemSchema] = Field(default_factory=list)
    activities: list[str] = Field(default_factory=list)
    explanation: str | None = Field(default=None, max_length=400)

    @field_validator("day", mode="before")
    @classmethod
    def normalize_day(cls, v) -> str:
        key = str(v or "").strip().lower()
        if key not in VALID_DAYS:
            raise ValueError(f"Invalid workout day: {v}")
        return VALID_DAYS[key]

    @field_validator("estimatedDuration", mode="before")
    @classmethod
    def validate_estimated_duration(cls, v) -> str | None:
        if v is None:
            return None
        text = str(v).strip()
        if not text:
            return None
        if text.startswith("-") or re.search(r"(?:^|\s)-\d+", text):
            raise ValueError("Workout duration cannot be negative")
        nums = [int(n) for n in re.findall(r"\d+", text)]
        if nums and any(n <= 0 or n > 240 for n in nums):
            raise ValueError("Workout duration must be between 1 and 240 minutes")
        return text

    @model_validator(mode="after")
    def ensure_active_day_has_exercises(self):
        if not self.isRestDay and len(self.exercises) == 0:
            raise ValueError(f"Workout day '{self.day}' must contain at least one exercise")
        return self


class WorkoutPlanSchema(BaseModel):
    planName: str = Field(..., min_length=2, max_length=150)
    level: str = Field(default="beginner", min_length=1, max_length=40)
    location: str = Field(default="home", min_length=1, max_length=80)
    daysPerWeek: int = Field(..., ge=1, le=7)
    goal: str | None = Field(default=None, max_length=120)
    schedule: list[WorkoutDaySchema] = Field(..., min_length=1, max_length=7)
    safetyNotes: list[str] = Field(..., min_length=1, max_length=20)
    generatedAt: str = Field(..., min_length=4, max_length=64)
    explanation: str | None = Field(default=None, max_length=500)


def _default_warmup() -> dict:
    return {
        "name": "Warm Up",
        "description": "Light cardio and dynamic stretching to prepare your body for the workout",
        "duration": "5-10 minutes",
        "exercises": [
            "Gentle marching or light cardio (2-3 minutes)",
            "Arm circles (30 seconds each direction)",
            "Controlled dynamic mobility (3-5 minutes)",
        ],
    }


def _default_cooldown() -> dict:
    return {
        "name": "Cool Down",
        "description": "Static stretching and controlled breathing to aid recovery",
        "duration": "5-10 minutes",
        "exercises": [
            "Light full-body stretching (5 minutes)",
            "Controlled deep breathing (1-2 minutes)",
        ],
    }


def _prepare_exercise_item(raw_ex: Any, order: int) -> dict[str, Any]:
    if not isinstance(raw_ex, dict):
        raise PlanValidationError("Each exercise entry must be an object")

    name = str(raw_ex.get("name") or "").strip()
    if len(name) < 2:
        raise PlanValidationError("Exercise name is required")

    meta = get_exercise_metadata(
        name,
        fallback_muscle=str(raw_ex.get("muscle") or ""),
        fallback_difficulty=str(raw_ex.get("difficulty") or "Beginner"),
    )

    candidate = {
        "name": name,
        "order": raw_ex.get("order") if raw_ex.get("order") is not None else order,
        "sets": raw_ex.get("sets"),
        "reps": raw_ex.get("reps"),
        "rest": raw_ex.get("rest") or "60 sec",
        "difficulty": raw_ex.get("difficulty") or meta.get("difficulty") or "Beginner",
        "muscle": str(raw_ex.get("muscle") or meta.get("muscle") or "Full Body").strip(),
        "description": str(raw_ex.get("description") or "").strip(),
        "instructions": raw_ex.get("instructions") if raw_ex.get("instructions") is not None else meta.get("instructions", []),
        "mistakes": raw_ex.get("mistakes") if raw_ex.get("mistakes") is not None else meta.get("mistakes", []),
        "video": get_exercise_video(name),
    }

    try:
        validated = ExerciseItemSchema.model_validate(candidate)
    except Exception as exc:
        raise PlanValidationError(f"Exercise validation failed: {exc}") from exc
    dumped = validated.model_dump()
    if not dumped["description"]:
        dumped["description"] = (
            f"Target muscle: {dumped['muscle']}. {dumped['sets']} sets of {dumped['reps']} reps "
            f"with {dumped['rest']} rest between sets."
        )
    return dumped


def validate_and_sanitize_plan(plan: Any, user_context: dict) -> dict[str, Any]:
    """Strictly validate a generated workout plan and enforce exercise safety & equipment filtering."""
    if not isinstance(plan, dict):
        raise PlanValidationError("Workout plan must be a JSON object")

    raw_schedule = plan.get("schedule")
    if not isinstance(raw_schedule, list) or len(raw_schedule) == 0 or len(raw_schedule) > 7:
        raise PlanValidationError("Workout plan must contain a non-empty schedule (1-7 days)")

    plan_name = str(plan.get("planName") or "").strip()
    if len(plan_name) < 2:
        goal_label = user_context.get("primary_goal") or "Personalized"
        plan_name = f"{goal_label} Workout Plan"

    raw_days = plan.get("daysPerWeek")
    if raw_days is None:
        raw_days = user_context.get("workout_days") or len(raw_schedule)
    if isinstance(raw_days, bool):
        raise PlanValidationError("daysPerWeek cannot be boolean")

    filtered_events: list[dict[str, Any]] = []
    sanitized_schedule: list[dict[str, Any]] = []
    active_days_with_exercises = 0

    for day_raw in raw_schedule:
        if not isinstance(day_raw, dict):
            raise PlanValidationError("Each schedule day must be an object")

        is_rest = bool(day_raw.get("isRestDay", False))
        day_name = day_raw.get("day")
        focus = str(day_raw.get("focus") or ("Rest / Active Recovery" if is_rest else "Workout")).strip()

        if is_rest:
            activities = day_raw.get("activities") or [
                "Light walking (20-30 minutes)",
                "Gentle mobility work",
                "Hydration and recovery focus",
            ]
            sanitized_schedule.append(
                {
                    "day": day_name,
                    "focus": focus,
                    "isRestDay": True,
                    "activities": [str(a).strip() for a in activities if str(a).strip()],
                }
            )
            continue

        raw_exercises = day_raw.get("exercises")
        if not isinstance(raw_exercises, list) or len(raw_exercises) == 0:
            raise PlanValidationError(f"Workout day '{day_name}' must contain at least one exercise")

        # Validate structure/bounds of every input exercise first
        validated_input_exercises = [
            _prepare_exercise_item(ex, order=idx + 1)
            for idx, ex in enumerate(raw_exercises)
        ]

        # Enforce safety & equipment filtering
        safe_exercises: list[dict[str, Any]] = []
        used_names_on_day: set[str] = set()

        for ex in validated_input_exercises:
            ex_norm = normalize_exercise_name(ex["name"])
            allowed, reasons = evaluate_exercise_safety(
                ex["name"], user_context, fallback_muscle=ex.get("muscle", "")
            )
            if allowed:
                if ex_norm not in used_names_on_day:
                    ex["order"] = len(safe_exercises) + 1
                    safe_exercises.append(ex)
                    used_names_on_day.add(ex_norm)
                continue

            # Find a verified safe + equipment-compatible substitute from the catalog
            alternatives = find_safe_alternatives(
                ex["name"],
                user_context,
                target_muscle=ex.get("muscle", ""),
                exclude_names=used_names_on_day,
                limit=1,
            )
            if alternatives:
                alt = alternatives[0]
                alt_ex = _prepare_exercise_item(
                    {
                        "name": alt["name"],
                        "sets": ex["sets"],
                        "reps": ex["reps"],
                        "rest": ex["rest"],
                        "difficulty": alt.get("difficulty") or ex["difficulty"],
                        "muscle": alt.get("muscle") or ex["muscle"],
                        "instructions": alt.get("instructions") or EXERCISE_CATALOG.get(alt["name"].lower(), {}).get("instructions", []),
                        "mistakes": alt.get("mistakes") or [],
                    },
                    order=len(safe_exercises) + 1,
                )
                safe_exercises.append(alt_ex)
                used_names_on_day.add(normalize_exercise_name(alt_ex["name"]))
                filtered_events.append(
                    {
                        "original": ex["name"],
                        "replacement": alt_ex["name"],
                        "reasons": reasons,
                    }
                )
            else:
                filtered_events.append(
                    {
                        "original": ex["name"],
                        "replacement": None,
                        "reasons": reasons,
                    }
                )

        if safe_exercises:
            active_days_with_exercises += 1
            sanitized_schedule.append(
                {
                    "day": day_name,
                    "focus": focus,
                    "isRestDay": False,
                    "estimatedDuration": day_raw.get("estimatedDuration") or "45 minutes",
                    "warmUp": day_raw.get("warmUp") or _default_warmup(),
                    "coolDown": day_raw.get("coolDown") or _default_cooldown(),
                    "exercises": safe_exercises,
                }
            )
        else:
            # Never force an unsafe exercise when no safe alternative exists
            sanitized_schedule.append(
                {
                    "day": day_name,
                    "focus": f"{focus} — Safety & Recovery Guidance",
                    "isRestDay": True,
                    "activities": [
                        "Planned movements for this day conflicted with your reported injuries, exclusions, or equipment.",
                        "Focus on pain-free gentle walking or rest, and consult a healthcare professional to clarify safe exercises.",
                    ],
                    "explanation": "No suitable equipment-compatible and restriction-safe exercises were available for this day.",
                }
            )

    safety_notes = build_safety_guidance_notes(user_context, filtered_events)
    extra_notes = [
        str(n).strip()
        for n in (plan.get("safetyNotes") or [])
        if isinstance(n, str) and n.strip() and "medically safe" not in n.lower()
    ]
    merged_notes = list(dict.fromkeys([*safety_notes, *extra_notes]))[:15]

    plan_explanation = None
    if active_days_with_exercises == 0:
        plan_explanation = (
            "No safe exercises matched all of your reported health restrictions, exclusions, and available equipment. "
            "Please clarify your restrictions or consult a healthcare professional before beginning a routine."
        )
        merged_notes.insert(0, plan_explanation)

    assembled = {
        "planName": plan_name,
        "level": str(plan.get("level") or user_context.get("fitness_experience") or "beginner").strip().lower(),
        "location": str(plan.get("location") or user_context.get("workout_location") or "home").strip().lower(),
        "daysPerWeek": int(raw_days),
        "goal": plan.get("goal") or user_context.get("primary_goal"),
        "schedule": sanitized_schedule,
        "safetyNotes": merged_notes[:15],
        "generatedAt": str(plan.get("generatedAt") or datetime.datetime.now(datetime.timezone.utc).isoformat()),
        "explanation": plan_explanation,
    }

    try:
        validated_plan = WorkoutPlanSchema.model_validate(assembled)
    except Exception as exc:
        raise PlanValidationError(f"Workout plan validation failed: {exc}") from exc

    return validated_plan.model_dump()
