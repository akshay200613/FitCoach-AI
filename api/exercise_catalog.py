from __future__ import annotations

import json
import re
from typing import Any
from exercise_videos import get_exercise_video, normalize_exercise_name, tokenize_exercise_name

# Canonical equipment keys used across user preferences and exercises
_EQUIPMENT_ALIASES = {
    "bodyweight": "bodyweight",
    "none": "bodyweight",
    "no equipment": "bodyweight",
    "dumbbell": "dumbbells",
    "dumbbells": "dumbbells",
    "db": "dumbbells",
    "barbell": "barbell",
    "barbells": "barbell",
    "ez bar": "barbell",
    "bench": "bench",
    "flat bench": "bench",
    "incline bench": "bench",
    "pull-up bar": "pullup_bar",
    "pull up bar": "pullup_bar",
    "pullup bar": "pullup_bar",
    "chin up bar": "pullup_bar",
    "kettlebell": "kettlebell",
    "kettlebells": "kettlebell",
    "kb": "kettlebell",
    "resistance band": "bands",
    "resistance bands": "bands",
    "band": "bands",
    "bands": "bands",
    "cable machine": "cable",
    "cable": "cable",
    "cables": "cable",
    "squat rack": "squat_rack",
    "power rack": "squat_rack",
    "rack": "squat_rack",
    "machines": "machines",
    "machine": "machines",
    "cardio machine": "cardio_machine",
    "cardio machines": "cardio_machine",
    "treadmill": "cardio_machine",
    "stationary bike": "cardio_machine",
    "rowing machine": "cardio_machine",
    "ab wheel": "ab_wheel",
}

_GYM_DEFAULT_EQUIPMENT = {
    "bodyweight",
    "dumbbells",
    "barbell",
    "bench",
    "pullup_bar",
    "kettlebell",
    "bands",
    "cable",
    "squat_rack",
    "machines",
    "cardio_machine",
    "ab_wheel",
}

# Structured metadata catalog covering built-in and common AI-generated exercises
EXERCISE_CATALOG: dict[str, dict[str, Any]] = {
    # CHEST
    "barbell bench press": {
        "name": "Barbell Bench Press",
        "muscle": "Chest",
        "muscle_group": "chest",
        "equipment": ["barbell", "bench"],
        "movement_pattern": "horizontal_push",
        "category": "compound",
        "joint_load": ["shoulder", "elbow", "wrist"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "incline barbell bench press": {
        "name": "Incline Barbell Bench Press",
        "muscle": "Upper Chest",
        "muscle_group": "chest",
        "equipment": ["barbell", "bench"],
        "movement_pattern": "horizontal_push",
        "category": "compound",
        "joint_load": ["shoulder", "elbow", "wrist"],
        "difficulty": "Advanced",
        "high_impact": False,
    },
    "dumbbell bench press": {
        "name": "Dumbbell Bench Press",
        "muscle": "Chest",
        "muscle_group": "chest",
        "equipment": ["dumbbells", "bench"],
        "movement_pattern": "horizontal_push",
        "category": "compound",
        "joint_load": ["shoulder", "elbow"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "floor dumbbell press": {
        "name": "Floor Dumbbell Press",
        "muscle": "Chest",
        "muscle_group": "chest",
        "equipment": ["dumbbells"],
        "movement_pattern": "horizontal_push",
        "category": "compound",
        "joint_load": ["shoulder", "elbow"],
        "difficulty": "Beginner",
        "high_impact": False,
        "instructions": [
            "Lie flat on the floor with knees bent and feet planted",
            "Hold dumbbells above chest with upper arms resting lightly on the floor at the bottom",
            "Press up until arms are extended without locking elbows",
            "Lower under control until triceps touch the floor",
        ],
        "mistakes": ["Bouncing elbows off the floor", "Flaring elbows to 90 degrees"],
    },
    "incline dumbbell press": {
        "name": "Incline Dumbbell Press",
        "muscle": "Upper Chest",
        "muscle_group": "chest",
        "equipment": ["dumbbells", "bench"],
        "movement_pattern": "horizontal_push",
        "category": "compound",
        "joint_load": ["shoulder", "elbow"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "dumbbell flyes": {
        "name": "Dumbbell Flyes",
        "muscle": "Chest",
        "muscle_group": "chest",
        "equipment": ["dumbbells", "bench"],
        "movement_pattern": "horizontal_push",
        "category": "isolation",
        "joint_load": ["shoulder"],
        "difficulty": "Beginner",
        "high_impact": False,
    },
    "cable crossover": {
        "name": "Cable Crossover",
        "muscle": "Chest",
        "muscle_group": "chest",
        "equipment": ["cable"],
        "movement_pattern": "horizontal_push",
        "category": "isolation",
        "joint_load": ["shoulder"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "chest dips": {
        "name": "Chest Dips",
        "muscle": "Lower Chest",
        "muscle_group": "chest",
        "equipment": ["bodyweight"],
        "movement_pattern": "horizontal_push",
        "category": "compound",
        "joint_load": ["shoulder", "elbow", "wrist"],
        "difficulty": "Advanced",
        "high_impact": False,
    },
    "push ups": {
        "name": "Push Ups",
        "muscle": "Chest",
        "muscle_group": "chest",
        "equipment": ["bodyweight"],
        "movement_pattern": "horizontal_push",
        "category": "compound",
        "joint_load": ["shoulder", "elbow", "wrist"],
        "difficulty": "Beginner",
        "high_impact": False,
    },
    "wide push ups": {
        "name": "Wide Push Ups",
        "muscle": "Chest",
        "muscle_group": "chest",
        "equipment": ["bodyweight"],
        "movement_pattern": "horizontal_push",
        "category": "compound",
        "joint_load": ["shoulder", "elbow", "wrist"],
        "difficulty": "Beginner",
        "high_impact": False,
    },
    "diamond push ups": {
        "name": "Diamond Push Ups",
        "muscle": "Inner Chest / Triceps",
        "muscle_group": "chest",
        "equipment": ["bodyweight"],
        "movement_pattern": "horizontal_push",
        "category": "compound",
        "joint_load": ["elbow", "wrist", "shoulder"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "incline push ups": {
        "name": "Incline Push Ups",
        "muscle": "Chest",
        "muscle_group": "chest",
        "equipment": ["bodyweight"],
        "movement_pattern": "horizontal_push",
        "category": "compound",
        "joint_load": ["shoulder", "elbow"],
        "difficulty": "Beginner",
        "high_impact": False,
        "instructions": [
            "Place hands shoulder-width apart on a sturdy elevated surface",
            "Keep core braced and body straight from head to heels",
            "Lower chest toward the edge with elbows at 45 degrees",
            "Press smoothly back up to start",
        ],
        "mistakes": ["Sagging hips", "Flaring elbows wide"],
    },

    # BACK
    "lat pulldown": {
        "name": "Lat Pulldown",
        "muscle": "Lats",
        "muscle_group": "back",
        "equipment": ["cable"],
        "movement_pattern": "vertical_pull",
        "category": "compound",
        "joint_load": ["shoulder", "elbow"],
        "difficulty": "Beginner",
        "high_impact": False,
    },
    "seated cable row": {
        "name": "Seated Cable Row",
        "muscle": "Mid Back",
        "muscle_group": "back",
        "equipment": ["cable"],
        "movement_pattern": "horizontal_pull",
        "category": "compound",
        "joint_load": ["elbow"],
        "difficulty": "Beginner",
        "high_impact": False,
    },
    "dumbbell row": {
        "name": "Dumbbell Row",
        "muscle": "Lats / Mid Back",
        "muscle_group": "back",
        "equipment": ["dumbbells"],
        "movement_pattern": "horizontal_pull",
        "category": "compound",
        "joint_load": ["lower_back", "elbow"],
        "difficulty": "Beginner",
        "high_impact": False,
    },
    "one arm dumbbell row": {
        "name": "One Arm Dumbbell Row",
        "muscle": "Back",
        "muscle_group": "back",
        "equipment": ["dumbbells"],
        "movement_pattern": "horizontal_pull",
        "category": "compound",
        "joint_load": ["lower_back", "elbow"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "barbell row": {
        "name": "Barbell Row",
        "muscle": "Back",
        "muscle_group": "back",
        "equipment": ["barbell"],
        "movement_pattern": "horizontal_pull",
        "category": "compound",
        "joint_load": ["lower_back", "spine", "elbow"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "t-bar row": {
        "name": "T-Bar Row",
        "muscle": "Mid Back",
        "muscle_group": "back",
        "equipment": ["barbell"],
        "movement_pattern": "horizontal_pull",
        "category": "compound",
        "joint_load": ["lower_back", "spine", "elbow"],
        "difficulty": "Advanced",
        "high_impact": False,
    },
    "pull ups": {
        "name": "Pull Ups",
        "muscle": "Lats",
        "muscle_group": "back",
        "equipment": ["pullup_bar"],
        "movement_pattern": "vertical_pull",
        "category": "compound",
        "joint_load": ["shoulder", "elbow"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "chin ups": {
        "name": "Chin Ups",
        "muscle": "Biceps / Lats",
        "muscle_group": "back",
        "equipment": ["pullup_bar"],
        "movement_pattern": "vertical_pull",
        "category": "compound",
        "joint_load": ["shoulder", "elbow"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "face pull": {
        "name": "Face Pull",
        "muscle": "Rear Delts / Upper Back",
        "muscle_group": "back",
        "equipment": ["cable"],
        "movement_pattern": "horizontal_pull",
        "category": "isolation",
        "joint_load": [],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "deadlift": {
        "name": "Deadlift",
        "muscle": "Full Back / Posterior Chain",
        "muscle_group": "back",
        "equipment": ["barbell"],
        "movement_pattern": "hinge",
        "category": "compound",
        "joint_load": ["lower_back", "spine", "hip", "knee"],
        "difficulty": "Advanced",
        "high_impact": False,
    },
    "superman": {
        "name": "Superman",
        "muscle": "Lower Back",
        "muscle_group": "back",
        "equipment": ["bodyweight"],
        "movement_pattern": "hinge",
        "category": "bodyweight",
        "joint_load": ["lower_back", "spine"],
        "difficulty": "Beginner",
        "high_impact": False,
    },
    "hyperextension": {
        "name": "Hyperextension",
        "muscle": "Lower Back",
        "muscle_group": "back",
        "equipment": ["bodyweight"],
        "movement_pattern": "hinge",
        "category": "bodyweight",
        "joint_load": ["lower_back", "spine"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "resistance band row": {
        "name": "Resistance Band Row",
        "muscle": "Mid Back",
        "muscle_group": "back",
        "equipment": ["bands"],
        "movement_pattern": "horizontal_pull",
        "category": "compound",
        "joint_load": [],
        "difficulty": "Beginner",
        "high_impact": False,
        "instructions": [
            "Anchor band securely at chest height or loop around feet while seated",
            "Pull handles toward ribs while squeezing shoulder blades",
            "Return with controlled tension",
        ],
        "mistakes": ["Shrugging shoulders", "Rounding back"],
    },

    # SHOULDERS
    "dumbbell shoulder press": {
        "name": "Dumbbell Shoulder Press",
        "muscle": "Shoulders",
        "muscle_group": "shoulders",
        "equipment": ["dumbbells"],
        "movement_pattern": "vertical_push",
        "category": "compound",
        "joint_load": ["shoulder", "elbow"],
        "difficulty": "Beginner",
        "high_impact": False,
    },
    "overhead press": {
        "name": "Overhead Press",
        "muscle": "Shoulders",
        "muscle_group": "shoulders",
        "equipment": ["barbell"],
        "movement_pattern": "vertical_push",
        "category": "compound",
        "joint_load": ["shoulder", "lower_back", "elbow"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "arnold press": {
        "name": "Arnold Press",
        "muscle": "Shoulders",
        "muscle_group": "shoulders",
        "equipment": ["dumbbells"],
        "movement_pattern": "vertical_push",
        "category": "compound",
        "joint_load": ["shoulder", "elbow"],
        "difficulty": "Advanced",
        "high_impact": False,
    },
    "lateral raise": {
        "name": "Lateral Raise",
        "muscle": "Side Delts",
        "muscle_group": "shoulders",
        "equipment": ["dumbbells"],
        "movement_pattern": "isolation",
        "category": "isolation",
        "joint_load": ["shoulder"],
        "difficulty": "Beginner",
        "high_impact": False,
    },
    "dumbbell lateral raise": {
        "name": "Dumbbell Lateral Raise",
        "muscle": "Side Delts",
        "muscle_group": "shoulders",
        "equipment": ["dumbbells"],
        "movement_pattern": "isolation",
        "category": "isolation",
        "joint_load": ["shoulder"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "front raise": {
        "name": "Front Raise",
        "muscle": "Front Delts",
        "muscle_group": "shoulders",
        "equipment": ["dumbbells"],
        "movement_pattern": "isolation",
        "category": "isolation",
        "joint_load": ["shoulder"],
        "difficulty": "Beginner",
        "high_impact": False,
    },
    "rear delt fly": {
        "name": "Rear Delt Fly",
        "muscle": "Rear Delts",
        "muscle_group": "shoulders",
        "equipment": ["dumbbells"],
        "movement_pattern": "horizontal_pull",
        "category": "isolation",
        "joint_load": ["lower_back"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "dumbbell shrugs": {
        "name": "Dumbbell Shrugs",
        "muscle": "Traps",
        "muscle_group": "shoulders",
        "equipment": ["dumbbells"],
        "movement_pattern": "isolation",
        "category": "isolation",
        "joint_load": ["neck"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },

    # BICEPS
    "dumbbell bicep curl": {
        "name": "Dumbbell Bicep Curl",
        "muscle": "Biceps",
        "muscle_group": "biceps",
        "equipment": ["dumbbells"],
        "movement_pattern": "isolation_curl",
        "category": "isolation",
        "joint_load": ["elbow", "wrist"],
        "difficulty": "Beginner",
        "high_impact": False,
    },
    "hammer curl": {
        "name": "Hammer Curl",
        "muscle": "Biceps / Forearms",
        "muscle_group": "biceps",
        "equipment": ["dumbbells"],
        "movement_pattern": "isolation_curl",
        "category": "isolation",
        "joint_load": ["elbow"],
        "difficulty": "Beginner",
        "high_impact": False,
    },
    "barbell curl": {
        "name": "Barbell Curl",
        "muscle": "Biceps",
        "muscle_group": "biceps",
        "equipment": ["barbell"],
        "movement_pattern": "isolation_curl",
        "category": "isolation",
        "joint_load": ["elbow", "wrist"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "concentration curl": {
        "name": "Concentration Curl",
        "muscle": "Biceps",
        "muscle_group": "biceps",
        "equipment": ["dumbbells"],
        "movement_pattern": "isolation_curl",
        "category": "isolation",
        "joint_load": ["elbow"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "preacher curl": {
        "name": "Preacher Curl",
        "muscle": "Biceps",
        "muscle_group": "biceps",
        "equipment": ["barbell", "bench"],
        "movement_pattern": "isolation_curl",
        "category": "isolation",
        "joint_load": ["elbow", "wrist"],
        "difficulty": "Advanced",
        "high_impact": False,
    },
    "resistance band curl": {
        "name": "Resistance Band Curl",
        "muscle": "Biceps",
        "muscle_group": "biceps",
        "equipment": ["bands"],
        "movement_pattern": "isolation_curl",
        "category": "isolation",
        "joint_load": ["elbow"],
        "difficulty": "Beginner",
        "high_impact": False,
        "instructions": [
            "Stand on the center of the band with feet shoulder-width apart",
            "Keep elbows tucked at sides and curl handles up",
            "Lower smoothly with control",
        ],
        "mistakes": ["Swinging torso", "Letting band snap back"],
    },

    # TRICEPS
    "tricep rope pushdown": {
        "name": "Tricep Rope Pushdown",
        "muscle": "Triceps",
        "muscle_group": "triceps",
        "equipment": ["cable"],
        "movement_pattern": "isolation_extension",
        "category": "isolation",
        "joint_load": ["elbow"],
        "difficulty": "Beginner",
        "high_impact": False,
    },
    "tricep pushdown": {
        "name": "Tricep Pushdown",
        "muscle": "Triceps",
        "muscle_group": "triceps",
        "equipment": ["cable"],
        "movement_pattern": "isolation_extension",
        "category": "isolation",
        "joint_load": ["elbow"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "bench dips": {
        "name": "Bench Dips",
        "muscle": "Triceps",
        "muscle_group": "triceps",
        "equipment": ["bodyweight"],
        "movement_pattern": "horizontal_push",
        "category": "bodyweight",
        "joint_load": ["shoulder", "elbow", "wrist"],
        "difficulty": "Beginner",
        "high_impact": False,
    },
    "tricep dips": {
        "name": "Tricep Dips",
        "muscle": "Triceps",
        "muscle_group": "triceps",
        "equipment": ["bodyweight"],
        "movement_pattern": "horizontal_push",
        "category": "compound",
        "joint_load": ["shoulder", "elbow", "wrist"],
        "difficulty": "Advanced",
        "high_impact": False,
    },
    "skull crushers": {
        "name": "Skull Crushers",
        "muscle": "Triceps",
        "muscle_group": "triceps",
        "equipment": ["barbell", "bench"],
        "movement_pattern": "isolation_extension",
        "category": "isolation",
        "joint_load": ["elbow", "wrist"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "close grip bench press": {
        "name": "Close Grip Bench Press",
        "muscle": "Triceps",
        "muscle_group": "triceps",
        "equipment": ["barbell", "bench"],
        "movement_pattern": "horizontal_push",
        "category": "compound",
        "joint_load": ["shoulder", "elbow", "wrist"],
        "difficulty": "Advanced",
        "high_impact": False,
    },
    "dumbbell tricep extension": {
        "name": "Dumbbell Tricep Extension",
        "muscle": "Triceps",
        "muscle_group": "triceps",
        "equipment": ["dumbbells"],
        "movement_pattern": "isolation_extension",
        "category": "isolation",
        "joint_load": ["elbow", "shoulder"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "tricep kickback": {
        "name": "Tricep Kickback",
        "muscle": "Triceps",
        "muscle_group": "triceps",
        "equipment": ["dumbbells"],
        "movement_pattern": "isolation_extension",
        "category": "isolation",
        "joint_load": ["elbow"],
        "difficulty": "Beginner",
        "high_impact": False,
        "instructions": [
            "Hinge slightly forward keeping back flat and upper arm pinned to side",
            "Extend elbow backward until arm is straight",
            "Squeeze triceps and lower slowly",
        ],
        "mistakes": ["Swinging upper arm", "Rounding lower back"],
    },

    # LEGS
    "leg press": {
        "name": "Leg Press",
        "muscle": "Quads / Glutes",
        "muscle_group": "legs",
        "equipment": ["machines"],
        "movement_pattern": "squat",
        "category": "compound",
        "joint_load": ["knee", "hip"],
        "difficulty": "Beginner",
        "high_impact": False,
    },
    "leg extension": {
        "name": "Leg Extension",
        "muscle": "Quads",
        "muscle_group": "legs",
        "equipment": ["machines"],
        "movement_pattern": "isolation",
        "category": "isolation",
        "joint_load": ["knee"],
        "difficulty": "Beginner",
        "high_impact": False,
    },
    "leg curl": {
        "name": "Leg Curl",
        "muscle": "Hamstrings",
        "muscle_group": "legs",
        "equipment": ["machines"],
        "movement_pattern": "hinge",
        "category": "isolation",
        "joint_load": ["knee"],
        "difficulty": "Beginner",
        "high_impact": False,
        "instructions": [
            "Adjust pad just above heels",
            "Curl weight smoothly toward glutes",
            "Lower under control without slamming stack",
        ],
        "mistakes": ["Lifting hips off bench", "Using momentum"],
    },
    "barbell squat": {
        "name": "Barbell Squat",
        "muscle": "Quads / Glutes",
        "muscle_group": "legs",
        "equipment": ["barbell", "squat_rack"],
        "movement_pattern": "squat",
        "category": "compound",
        "joint_load": ["knee", "lower_back", "spine", "hip"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "goblet squat": {
        "name": "Goblet Squat",
        "muscle": "Quads / Glutes",
        "muscle_group": "legs",
        "equipment": ["dumbbells"],
        "movement_pattern": "squat",
        "category": "compound",
        "joint_load": ["knee", "hip"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "bodyweight squat": {
        "name": "Bodyweight Squat",
        "muscle": "Quads / Glutes",
        "muscle_group": "legs",
        "equipment": ["bodyweight"],
        "movement_pattern": "squat",
        "category": "bodyweight",
        "joint_load": ["knee", "hip"],
        "difficulty": "Beginner",
        "high_impact": False,
    },
    "romanian deadlift": {
        "name": "Romanian Deadlift",
        "muscle": "Hamstrings / Glutes",
        "muscle_group": "legs",
        "equipment": ["barbell"],
        "movement_pattern": "hinge",
        "category": "compound",
        "joint_load": ["lower_back", "spine", "hip"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "dumbbell romanian deadlift": {
        "name": "Dumbbell Romanian Deadlift",
        "muscle": "Hamstrings / Glutes",
        "muscle_group": "legs",
        "equipment": ["dumbbells"],
        "movement_pattern": "hinge",
        "category": "compound",
        "joint_load": ["lower_back", "hip"],
        "difficulty": "Beginner",
        "high_impact": False,
        "instructions": [
            "Hold dumbbells in front of thighs with soft knees",
            "Push hips back while keeping spine neutral",
            "Lower to mid-shin feeling a hamstring stretch, then drive hips forward",
        ],
        "mistakes": ["Rounding lower back", "Squatting instead of hinging"],
    },
    "walking lunges": {
        "name": "Walking Lunges",
        "muscle": "Quads / Glutes",
        "muscle_group": "legs",
        "equipment": ["bodyweight"],
        "movement_pattern": "lunge",
        "category": "compound",
        "joint_load": ["knee", "hip", "ankle"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "lunges": {
        "name": "Lunges",
        "muscle": "Quads / Glutes",
        "muscle_group": "legs",
        "equipment": ["bodyweight"],
        "movement_pattern": "lunge",
        "category": "bodyweight",
        "joint_load": ["knee", "hip", "ankle"],
        "difficulty": "Beginner",
        "high_impact": False,
    },
    "bulgarian split squat": {
        "name": "Bulgarian Split Squat",
        "muscle": "Quads / Glutes",
        "muscle_group": "legs",
        "equipment": ["bodyweight"],
        "movement_pattern": "lunge",
        "category": "compound",
        "joint_load": ["knee", "hip", "ankle"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "hip thrust": {
        "name": "Hip Thrust",
        "muscle": "Glutes",
        "muscle_group": "legs",
        "equipment": ["bench"],
        "movement_pattern": "hinge",
        "category": "compound",
        "joint_load": ["hip"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "glute bridge": {
        "name": "Glute Bridge",
        "muscle": "Glutes",
        "muscle_group": "legs",
        "equipment": ["bodyweight"],
        "movement_pattern": "hinge",
        "category": "bodyweight",
        "joint_load": [],
        "difficulty": "Beginner",
        "high_impact": False,
        "instructions": [
            "Lie on your back with knees bent and feet flat on the floor",
            "Brace your core and drive through heels to lift hips",
            "Squeeze glutes at the top without arching lower back",
            "Lower slowly to start",
        ],
        "mistakes": ["Hyperextending lower back", "Pushing through toes"],
    },
    "calf raise": {
        "name": "Calf Raise",
        "muscle": "Calves",
        "muscle_group": "legs",
        "equipment": ["bodyweight"],
        "movement_pattern": "isolation",
        "category": "bodyweight",
        "joint_load": ["ankle"],
        "difficulty": "Beginner",
        "high_impact": False,
    },
    "standing calf raise": {
        "name": "Standing Calf Raise",
        "muscle": "Calves",
        "muscle_group": "legs",
        "equipment": ["bodyweight"],
        "movement_pattern": "isolation",
        "category": "bodyweight",
        "joint_load": ["ankle"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },

    # ABS / CORE
    "crunches": {
        "name": "Crunches",
        "muscle": "Abs",
        "muscle_group": "abs",
        "equipment": ["bodyweight"],
        "movement_pattern": "core_flexion",
        "category": "core",
        "joint_load": ["lower_back", "spine", "neck"],
        "difficulty": "Beginner",
        "high_impact": False,
    },
    "bicycle crunches": {
        "name": "Bicycle Crunches",
        "muscle": "Abs / Obliques",
        "muscle_group": "abs",
        "equipment": ["bodyweight"],
        "movement_pattern": "core_flexion",
        "category": "core",
        "joint_load": ["lower_back", "spine", "neck"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "plank": {
        "name": "Plank",
        "muscle": "Core",
        "muscle_group": "abs",
        "equipment": ["bodyweight"],
        "movement_pattern": "core_stability",
        "category": "core",
        "joint_load": ["wrist", "shoulder"],
        "difficulty": "Beginner",
        "high_impact": False,
    },
    "side plank": {
        "name": "Side Plank",
        "muscle": "Obliques",
        "muscle_group": "abs",
        "equipment": ["bodyweight"],
        "movement_pattern": "core_stability",
        "category": "core",
        "joint_load": ["shoulder", "wrist"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "dead bug": {
        "name": "Dead Bug",
        "muscle": "Core",
        "muscle_group": "abs",
        "equipment": ["bodyweight"],
        "movement_pattern": "core_stability",
        "category": "core",
        "joint_load": [],
        "difficulty": "Beginner",
        "high_impact": False,
        "instructions": [
            "Lie on your back with knees bent at 90 degrees and arms straight up",
            "Press lower back gently into the floor",
            "Slowly extend opposite arm and leg without letting lower back arch",
            "Return to start and alternate sides",
        ],
        "mistakes": ["Arching lower back off floor", "Moving too quickly"],
    },
    "cable crunch": {
        "name": "Cable Crunch",
        "muscle": "Abs",
        "muscle_group": "abs",
        "equipment": ["cable"],
        "movement_pattern": "core_flexion",
        "category": "core",
        "joint_load": ["spine", "knee"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "russian twist": {
        "name": "Russian Twist",
        "muscle": "Obliques",
        "muscle_group": "abs",
        "equipment": ["bodyweight"],
        "movement_pattern": "rotation",
        "category": "core",
        "joint_load": ["lower_back", "spine"],
        "difficulty": "Intermediate",
        "high_impact": False,
    },
    "mountain climbers": {
        "name": "Mountain Climbers",
        "muscle": "Core / Cardio",
        "muscle_group": "abs",
        "equipment": ["bodyweight"],
        "movement_pattern": "core_stability",
        "category": "cardio",
        "joint_load": ["wrist", "shoulder", "knee"],
        "difficulty": "Intermediate",
        "high_impact": True,
    },
    "hanging leg raise": {
        "name": "Hanging Leg Raise",
        "muscle": "Abs",
        "muscle_group": "abs",
        "equipment": ["pullup_bar"],
        "movement_pattern": "core_flexion",
        "category": "core",
        "joint_load": ["shoulder", "lower_back"],
        "difficulty": "Advanced",
        "high_impact": False,
    },
    "ab rollout": {
        "name": "Ab Rollout",
        "muscle": "Core",
        "muscle_group": "abs",
        "equipment": ["ab_wheel"],
        "movement_pattern": "core_stability",
        "category": "core",
        "joint_load": ["lower_back", "shoulder", "wrist", "knee"],
        "difficulty": "Advanced",
        "high_impact": False,
    },
    "v-ups": {
        "name": "V-Ups",
        "muscle": "Abs",
        "muscle_group": "abs",
        "equipment": ["bodyweight"],
        "movement_pattern": "core_flexion",
        "category": "core",
        "joint_load": ["lower_back", "spine"],
        "difficulty": "Advanced",
        "high_impact": False,
    },

    # CARDIO
    "cardio finisher": {
        "name": "Cardio Finisher",
        "muscle": "Cardiovascular",
        "muscle_group": "cardio",
        "equipment": ["bodyweight"],
        "movement_pattern": "cardio",
        "category": "cardio",
        "joint_load": [],
        "difficulty": "Beginner",
        "high_impact": False,
    },
    "jumping jacks": {
        "name": "Jumping Jacks",
        "muscle": "Cardiovascular",
        "muscle_group": "cardio",
        "equipment": ["bodyweight"],
        "movement_pattern": "cardio",
        "category": "cardio",
        "joint_load": ["knee", "ankle", "shoulder"],
        "difficulty": "Beginner",
        "high_impact": True,
    },
    "burpees": {
        "name": "Burpees",
        "muscle": "Full Body / Cardio",
        "muscle_group": "cardio",
        "equipment": ["bodyweight"],
        "movement_pattern": "cardio",
        "category": "cardio",
        "joint_load": ["knee", "wrist", "shoulder", "lower_back", "ankle"],
        "difficulty": "Intermediate",
        "high_impact": True,
    },
    "box jumps": {
        "name": "Box Jumps",
        "muscle": "Legs / Cardio",
        "muscle_group": "cardio",
        "equipment": ["bodyweight"],
        "movement_pattern": "squat",
        "category": "cardio",
        "joint_load": ["knee", "ankle"],
        "difficulty": "Intermediate",
        "high_impact": True,
    },
    "stationary bike": {
        "name": "Stationary Bike",
        "muscle": "Cardiovascular / Legs",
        "muscle_group": "cardio",
        "equipment": ["cardio_machine"],
        "movement_pattern": "cardio",
        "category": "cardio",
        "joint_load": ["knee"],
        "difficulty": "Beginner",
        "high_impact": False,
    },
}


def normalize_equipment_list(raw_equipment: Any, workout_location: str | None = None) -> set[str]:
    """Resolve user-available equipment strictly without assuming missing equipment exists."""
    items: list[str] = []
    if isinstance(raw_equipment, str) and raw_equipment.strip():
        try:
            parsed = json.loads(raw_equipment)
            if isinstance(parsed, list):
                items = [str(x) for x in parsed if x]
        except Exception:
            items = [x.strip() for x in raw_equipment.split(",") if x.strip()]
    elif isinstance(raw_equipment, list):
        items = [str(x) for x in raw_equipment if x]

    available: set[str] = {"bodyweight"}
    explicitly_set = False
    for item in items:
        explicitly_set = True
        norm = _EQUIPMENT_ALIASES.get(item.strip().lower())
        if norm:
            available.add(norm)
        else:
            # Handle composite labels like "Dumbbells (adjustable)"
            low = item.strip().lower()
            for alias, canonical in _EQUIPMENT_ALIASES.items():
                if alias in low:
                    available.add(canonical)

    if not explicitly_set:
        loc = (workout_location or "").strip().lower()
        if "gym" in loc:
            return set(_GYM_DEFAULT_EQUIPMENT)
        # Do not assume dumbbells/barbells/machines for home/outdoors/unspecified unless user listed them
        return {"bodyweight"}

    return available


def _parse_excluded_terms(raw_avoid: str | None) -> list[str]:
    if not raw_avoid or not str(raw_avoid).strip():
        return []
    parts = re.split(r"[,;\n/|]+|\band\b", str(raw_avoid), flags=re.IGNORECASE)
    cleaned = []
    for p in parts:
        norm = normalize_exercise_name(p)
        if norm and norm not in {"none", "n a", "na", "nothing", "nil", "no"}:
            cleaned.append(norm)
    return cleaned


def _extract_restrictions(user_context: dict) -> dict[str, Any]:
    injuries_raw = str(user_context.get("injuries") or "").strip()
    joint_pain_raw = str(user_context.get("joint_pain") or "").strip()
    medical_raw = str(user_context.get("medical_conditions") or "").strip()
    avoid_raw = str(user_context.get("exercises_to_avoid") or "").strip()

    combined_health = f"{injuries_raw} {joint_pain_raw} {medical_raw}".lower()
    none_tokens = {"", "none", "n/a", "na", "nil", "no", "healthy", "nothing"}

    has_health_text = any(
        t.strip().lower() not in none_tokens
        for t in (injuries_raw, joint_pain_raw, medical_raw)
        if t and t.strip()
    )

    restricted_joints: set[str] = set()
    joint_keywords = {
        "knee": ("knee", "knees", "patella", "acl", "mcl", "meniscus"),
        "shoulder": ("shoulder", "shoulders", "rotator", "impingement", "deltoid", "clavicle"),
        "lower_back": ("back", "lumbar", "spine", "spinal", "disc", "herniat", "sciatica", "si joint"),
        "spine": ("spine", "spinal", "disc", "herniat", "sciatica", "scoliosis"),
        "elbow": ("elbow", "elbows", "tennis elbow", "golfer", "tendonitis", "tendinitis"),
        "wrist": ("wrist", "wrists", "carpal", "forearm pain"),
        "hip": ("hip", "hips", "groin", "labrum", "piriformis"),
        "ankle": ("ankle", "ankles", "achilles", "foot", "feet", "plantar", "shin"),
        "neck": ("neck", "cervical", "traps pain"),
    }
    for joint, kws in joint_keywords.items():
        if any(kw in combined_health for kw in kws):
            restricted_joints.add(joint)

    avoid_high_impact = bool(
        restricted_joints & {"knee", "ankle", "lower_back", "spine", "hip"}
        or any(
            kw in combined_health
            for kw in (
                "heart",
                "cardiac",
                "hypertension",
                "blood pressure",
                "asthma",
                "dizz",
                "chest pain",
                "pregnan",
                "arrhythmia",
                "syncope",
            )
        )
    )

    unclear_or_severe = bool(
        has_health_text
        and (
            not restricted_joints
            or any(
                kw in combined_health
                for kw in ("surgery", "fracture", "broken", "chest pain", "faint", "severe", "post-op", "tear", "torn")
            )
        )
    )

    return {
        "excluded_terms": _parse_excluded_terms(avoid_raw),
        "restricted_joints": restricted_joints,
        "avoid_high_impact": avoid_high_impact,
        "has_health_text": has_health_text,
        "unclear_or_severe": unclear_or_severe,
        "available_equipment": normalize_equipment_list(
            user_context.get("equipment"),
            user_context.get("workout_location"),
        ),
    }


def _slugify_id(name: str) -> str:
    return normalize_exercise_name(name).replace(" ", "-")


_EQUIPMENT_LABELS = {
    "bodyweight": "Bodyweight",
    "dumbbells": "Dumbbells",
    "barbell": "Barbell",
    "bench": "Bench",
    "pullup_bar": "Pull-Up Bar",
    "kettlebell": "Kettlebell",
    "bands": "Resistance Bands",
    "cable": "Cable Machine",
    "squat_rack": "Squat Rack",
    "machines": "Gym Machines",
    "cardio_machine": "Cardio Machine",
    "ab_wheel": "Ab Wheel",
}

_DEFAULT_CUES_BY_PATTERN = {
    "horizontal_push": (
        ["Set shoulder blades down and back", "Lower with control to a comfortable range", "Press smoothly without locking elbows"],
        ["Flaring elbows straight out", "Bouncing at the bottom", "Arching lower back excessively"],
    ),
    "vertical_push": (
        ["Brace your core and keep ribs stacked over hips", "Press overhead smoothly in a controlled arc", "Lower under control to starting position"],
        ["Overarching lower back", "Shrugging shoulders up toward ears", "Using leg momentum unintentionally"],
    ),
    "horizontal_pull": (
        ["Brace torso and keep spine neutral", "Drive elbows back to squeeze mid-back", "Lower slowly with full control"],
        ["Rounding upper/lower back", "Jerking with momentum", "Shrugging shoulders upward"],
    ),
    "vertical_pull": (
        ["Start with shoulders engaged down away from ears", "Pull chest toward bar or handle smoothly", "Control the upward/eccentric phase"],
        ["Swinging legs or torso", "Using partial range of motion", "Rolling shoulders forward"],
    ),
    "squat": (
        ["Brace core and distribute weight across midfoot", "Track knees smoothly in line with toes", "Drive evenly through feet to stand"],
        ["Knees caving inward", "Heels lifting off the floor", "Rounding lower back at depth"],
    ),
    "hinge": (
        ["Maintain a neutral spine throughout the movement", "Push hips back rather than bending purely at the waist", "Drive hips forward and squeeze glutes cleanly"],
        ["Rounding the lower back", "Overextending hips at the top", "Letting weight drift forward"],
    ),
    "core": (
        ["Brace abdominal wall before moving", "Move slowly without lower-back compensation", "Breathe steadily throughout each rep"],
        ["Allowing lower back to sag or arch", "Pulling on the neck", "Rushing reps with momentum"],
    ),
}


def _enrich_metadata(meta: dict[str, Any], include_video: bool = False) -> dict[str, Any]:
    out = dict(meta)
    name = str(out.get("name") or "").strip()
    out["id"] = out.get("id") or _slugify_id(name)

    muscle_str = str(out.get("muscle") or "").strip()
    parts = [p.strip() for p in re.split(r"[/,]+", muscle_str) if p.strip()]
    out["primary_muscle"] = out.get("primary_muscle") or (parts[0] if parts else str(out.get("muscle_group") or "Full Body").capitalize())
    out["secondary_muscles"] = list(out.get("secondary_muscles") or (parts[1:] if len(parts) > 1 else []))

    eq_codes = list(out.get("equipment") or ["bodyweight"])
    out["equipment"] = eq_codes
    out["equipment_labels"] = [_EQUIPMENT_LABELS.get(c, c.replace("_", " ").title()) for c in eq_codes]

    pattern = out.get("movement_pattern") or "compound"
    default_inst, default_mistakes = _DEFAULT_CUES_BY_PATTERN.get(
        pattern,
        (
            ["Brace your core and set stable posture", "Move through a pain-free controlled range", "Control both lifting and lowering phases"],
            ["Using excessive momentum", "Rushing tempo", "Pushing through sharp discomfort"],
        ),
    )
    if not out.get("instructions"):
        out["instructions"] = list(default_inst)
    if not out.get("mistakes"):
        out["mistakes"] = list(default_mistakes)
    if include_video:
        out["video"] = get_exercise_video(name)
    return out


def get_exercise_metadata(exercise_name: str, fallback_muscle: str = "", fallback_difficulty: str = "Beginner") -> dict[str, Any]:
    """Return structured metadata for a known exercise or conservatively infer it."""
    raw = str(exercise_name or "").strip()
    key = raw.lower()
    if key in EXERCISE_CATALOG:
        return _enrich_metadata(EXERCISE_CATALOG[key])

    norm = normalize_exercise_name(raw.replace("-", " ").replace("_", " "))
    for cat_key, meta in EXERCISE_CATALOG.items():
        if normalize_exercise_name(cat_key) == norm or _slugify_id(meta["name"]) == key:
            return _enrich_metadata(meta)

    # Heuristic inference for unfamiliar AI-generated names
    low = key
    equipment: list[str] = []
    if "barbell" in low or "ez bar" in low:
        equipment.append("barbell")
        if "bench" in low:
            equipment.append("bench")
        if "squat" in low and "rack" not in equipment:
            equipment.append("squat_rack")
    elif "dumbbell" in low or "db " in low:
        equipment.append("dumbbells")
        if "incline" in low or "decline" in low or "bench press" in low:
            equipment.append("bench")
    elif "cable" in low or "pulldown" in low or "pushdown" in low or "crossover" in low:
        equipment.append("cable")
    elif "kettlebell" in low:
        equipment.append("kettlebell")
    elif "band" in low:
        equipment.append("bands")
    elif "machine" in low or "leg press" in low or "leg extension" in low or "leg curl" in low or "pec deck" in low or "smith" in low:
        equipment.append("machines")
    elif "pull up" in low or "pull-up" in low or "chin up" in low or "chin-up" in low or "hanging" in low:
        equipment.append("pullup_bar")
    elif "treadmill" in low or "elliptical" in low or "stationary bike" in low or "rowing machine" in low:
        equipment.append("cardio_machine")
    else:
        equipment.append("bodyweight")

    joint_load: list[str] = []
    if any(k in low for k in ("squat", "lunge", "leg press", "leg extension", "leg curl", "jump", "step up", "burpee")):
        joint_load.append("knee")
    if any(k in low for k in ("deadlift", "row", "good morning", "hyperextension", "crunch", "sit up", "sit-up", "twist", "rollout")):
        joint_load.extend(["lower_back", "spine"])
    if any(k in low for k in ("press", "raise", "fly", "dip", "pull up", "pull-up", "chin up", "chin-up", "overhead")):
        joint_load.append("shoulder")
    if any(k in low for k in ("curl", "extension", "skull crusher", "dip", "pushdown", "press")):
        joint_load.append("elbow")
    if any(k in low for k in ("push up", "push-up", "plank", "handstand")):
        joint_load.append("wrist")
    if any(k in low for k in ("calf", "jump", "rope", "run", "jog")):
        joint_load.append("ankle")

    high_impact = any(k in low for k in ("jump", "burpee", "sprint", "plyo", "high knee", "mountain climber"))

    return _enrich_metadata({
        "name": raw,
        "muscle": fallback_muscle or "Full Body",
        "muscle_group": _infer_muscle_group(low, fallback_muscle),
        "equipment": equipment,
        "movement_pattern": "compound" if len(joint_load) >= 2 else "isolation",
        "category": "cardio" if high_impact else "general",
        "joint_load": list(dict.fromkeys(joint_load)),
        "difficulty": fallback_difficulty or "Beginner",
        "high_impact": high_impact,
    })


def _infer_muscle_group(low_name: str, fallback_muscle: str = "") -> str:
    combined = f"{low_name} {fallback_muscle}".lower()
    if any(k in combined for k in ("chest", "pec", "bench press", "push up", "push-up", "crossover")):
        return "chest"
    if any(k in combined for k in ("back", "lat", "row", "pull up", "pull-up", "pulldown", "deadlift", "superman")):
        return "back"
    if any(k in combined for k in ("shoulder", "delt", "overhead", "arnold", "lateral raise", "front raise", "trap", "shrug")):
        return "shoulders"
    if any(k in combined for k in ("bicep", "curl")):
        return "biceps"
    if any(k in combined for k in ("tricep", "pushdown", "skull crusher", "kickback")):
        return "triceps"
    if any(k in combined for k in ("leg", "quad", "hamstring", "glute", "calf", "calves", "squat", "lunge", "hip thrust")):
        return "legs"
    if any(k in combined for k in ("ab", "core", "oblique", "plank", "crunch", "dead bug", "russian twist")):
        return "abs"
    if any(k in combined for k in ("cardio", "run", "bike", "jump", "burpee")):
        return "cardio"
    return "abs"


def evaluate_exercise_safety(exercise_name: str, user_context: dict, fallback_muscle: str = "") -> tuple[bool, list[str]]:
    """Evaluate an exercise against exclusions, equipment, injuries, joint pain, and health notes."""
    restrictions = _extract_restrictions(user_context)
    meta = get_exercise_metadata(exercise_name, fallback_muscle=fallback_muscle)
    reasons: list[str] = []

    norm_ex = normalize_exercise_name(exercise_name)
    ex_tokens = set(tokenize_exercise_name(exercise_name))

    # 1. Explicit exclusions
    for term in restrictions["excluded_terms"]:
        term_tokens = set(tokenize_exercise_name(term))
        if term == norm_ex or term in norm_ex or (term_tokens and term_tokens <= ex_tokens):
            reasons.append(f"excluded by user ({term})")
            break

    # 2. Equipment availability
    needed_eq = set(meta.get("equipment") or ["bodyweight"])
    available_eq = restrictions["available_equipment"]
    missing_eq = needed_eq - available_eq
    if missing_eq:
        reasons.append(f"missing equipment ({', '.join(sorted(missing_eq))})")

    # 3. Joint pain / injury loading
    loaded_joints = set(meta.get("joint_load") or [])
    conflicting_joints = loaded_joints & restrictions["restricted_joints"]
    if conflicting_joints:
        reasons.append(f"loads affected area ({', '.join(sorted(conflicting_joints))})")

    # 4. Impact / medical intensity screen
    if restrictions["avoid_high_impact"] and meta.get("high_impact"):
        reasons.append("high-impact intensity restricted by reported health/joint limitations")

    return (len(reasons) == 0), reasons


def find_safe_alternatives(
    exercise_name: str,
    user_context: dict,
    *,
    target_muscle: str = "",
    exclude_names: set[str] | None = None,
    limit: int = 3,
) -> list[dict[str, Any]]:
    """Return safe, equipment-compatible alternatives from the catalog for a muscle group."""
    meta = get_exercise_metadata(exercise_name, fallback_muscle=target_muscle)
    target_group = meta.get("muscle_group") or _infer_muscle_group(str(exercise_name).lower(), target_muscle)
    already_used = {normalize_exercise_name(n) for n in (exclude_names or set())}
    already_used.add(normalize_exercise_name(exercise_name))

    candidates: list[dict[str, Any]] = []
    for _, entry in EXERCISE_CATALOG.items():
        if entry.get("muscle_group") != target_group:
            continue
        norm = normalize_exercise_name(entry["name"])
        if norm in already_used:
            continue
        allowed, _ = evaluate_exercise_safety(entry["name"], user_context, fallback_muscle=entry.get("muscle", ""))
        if allowed:
            candidates.append(dict(entry))

    # Prefer matching movement pattern first, then easier/safer difficulty
    pattern = meta.get("movement_pattern")
    diff_rank = {"Beginner": 0, "Intermediate": 1, "Advanced": 2}
    candidates.sort(
        key=lambda c: (
            0 if c.get("movement_pattern") == pattern else 1,
            len(c.get("joint_load") or []),
            diff_rank.get(c.get("difficulty", "Beginner"), 1),
        )
    )
    return [_enrich_metadata(c) for c in candidates[:limit]]


def _build_alternative_reason(
    source_meta: dict[str, Any],
    alt_meta: dict[str, Any],
    restricted_joints: set[str],
) -> str:
    """Explain transparently why an alternative fits muscle group, equipment, and restrictions."""
    parts: list[str] = []
    alt_primary = alt_meta.get("primary_muscle") or alt_meta.get("muscle") or alt_meta.get("muscle_group")
    if alt_meta.get("movement_pattern") == source_meta.get("movement_pattern"):
        pat_label = str(alt_meta.get("movement_pattern") or "movement").replace("_", " ")
        parts.append(f"Targets {alt_primary} with a similar {pat_label} pattern")
    else:
        parts.append(f"Targets the same {alt_primary} muscle group")

    eq_labels = alt_meta.get("equipment_labels") or ["Bodyweight"]
    parts.append(f"uses {', '.join(eq_labels).lower()}")

    src_joints = set(source_meta.get("joint_load") or [])
    alt_joints = set(alt_meta.get("joint_load") or [])
    avoided = (src_joints & restricted_joints) - alt_joints
    if avoided:
        parts.append(f"reduces direct load on {', '.join(sorted(j.replace('_', ' ') for j in avoided))}")
    elif restricted_joints:
        parts.append("avoids direct load on your reported sensitive area(s)")

    return "; ".join(parts).capitalize() + "."


def find_exercise_alternatives_with_reasons(
    exercise_name_or_id: str,
    user_context: dict,
    *,
    target_muscle: str = "",
    exclude_names: set[str] | None = None,
    limit: int = 4,
) -> dict[str, Any]:
    """
    Find structured exercise alternatives matching muscle group, movement pattern,
    available equipment, experience level, exclusions, and joint restrictions.
    Never claims medical safety; returns an explicit message if none qualify.
    """
    source_meta = _enrich_metadata(
        get_exercise_metadata(exercise_name_or_id, fallback_muscle=target_muscle),
        include_video=True,
    )
    restrictions = _extract_restrictions(user_context)
    exp = str(user_context.get("fitness_experience") or "beginner").lower()
    max_diff_rank = {"beginner": 1, "intermediate": 2, "advanced": 2}.get(exp, 2)
    diff_rank = {"Beginner": 0, "Intermediate": 1, "Advanced": 2}

    target_group = source_meta.get("muscle_group") or _infer_muscle_group(
        str(exercise_name_or_id).lower(), target_muscle
    )
    already_used = {normalize_exercise_name(n) for n in (exclude_names or set()) if n}
    already_used.add(normalize_exercise_name(source_meta["name"]))

    candidates: list[dict[str, Any]] = []
    for _, entry in EXERCISE_CATALOG.items():
        if entry.get("muscle_group") != target_group:
            continue
        norm = normalize_exercise_name(entry["name"])
        if norm in already_used:
            continue
        allowed, _ = evaluate_exercise_safety(
            entry["name"], user_context, fallback_muscle=entry.get("muscle", "")
        )
        if not allowed:
            continue
        enriched = _enrich_metadata(entry, include_video=True)
        enriched["reason"] = _build_alternative_reason(
            source_meta, enriched, restrictions["restricted_joints"]
        )
        candidates.append(enriched)

    pattern = source_meta.get("movement_pattern")
    # Prefer appropriate experience level, matching pattern, lower joint load
    filtered_by_exp = [
        c for c in candidates if diff_rank.get(c.get("difficulty", "Beginner"), 0) <= max_diff_rank
    ]
    ranked = filtered_by_exp if filtered_by_exp else candidates
    ranked.sort(
        key=lambda c: (
            0 if c.get("movement_pattern") == pattern else 1,
            diff_rank.get(c.get("difficulty", "Beginner"), 1),
            len(c.get("joint_load") or []),
            c.get("name", ""),
        )
    )
    selected = ranked[:limit]

    message = ""
    if not selected:
        message = (
            "No suitable exercise alternatives matched your available equipment "
            "and reported restrictions for this movement."
        )

    return {
        "source_exercise": source_meta,
        "alternatives": selected,
        "message": message,
    }


def build_safety_guidance_notes(
    user_context: dict,
    filtered_events: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Generate transparent, non-diagnostic safety notes reflecting user restrictions."""
    restrictions = _extract_restrictions(user_context)
    notes = [
        "Always warm up before starting your workout.",
        "Stay hydrated throughout your workout.",
        "If you experience chest pain, dizziness, numbness, or sharp joint discomfort, stop exercising immediately.",
        "Progress gradually and prioritize proper form over heavy weights.",
        "This workout guidance is educational and is not medical diagnosis, rehabilitation, or a substitute for clinical care.",
    ]

    if restrictions["restricted_joints"]:
        areas = ", ".join(sorted(j.replace("_", " ") for j in restrictions["restricted_joints"]))
        notes.insert(
            0,
            f"Exercises placing direct load on your reported sensitive area(s) ({areas}) were filtered or omitted to reduce aggravation risk. Stop immediately if any movement causes discomfort.",
        )

    if restrictions["unclear_or_severe"]:
        notes.insert(
            0,
            "Because your reported medical/injury details include broad or potentially severe restrictions, please consult a qualified healthcare professional before starting and clarify which movements feel safe for you.",
        )

    if filtered_events:
        omitted_names = [e["original"] for e in filtered_events if not e.get("replacement")]
        if omitted_names:
            notes.insert(
                0,
                f"Some exercises ({', '.join(omitted_names[:5])}) were omitted because no suitable equipment-compatible and restriction-safe substitute was available.",
            )

    return notes
