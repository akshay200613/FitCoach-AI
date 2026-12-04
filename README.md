# FitCoach AI

FitCoach AI is an AI-assisted personal fitness platform built with **React 19, Vite 8, Tailwind CSS 4** on the frontend and **FastAPI (Python)** on the backend, supporting both **PostgreSQL** (production) and **SQLite** (local development) and single-project deployment on **Vercel**.

---

## Key Features

- **5-Step Onboarding & Profile Management**: Collects age, gender, height, current/target weight, injuries, joint pain, medical conditions, exercises to avoid, training experience, location, weekly availability, duration preferences, equipment, and fitness goals.
- **Workout Plan Generation (Gemini + Deterministic Fallback)**:
  - Integrates with the Google Gemini API (`x-goog-api-key` header) with retries, timeout handling, error classification, and strict Pydantic schema validation (`ai_schemas.py`).
  - Falls back automatically to a deterministic workout generator when Gemini is unavailable or returns invalid output.
  - Normalizes workout durations (`15-30 min`, `30-45 min`, `45-60 min`, `60-90 min`, and `min`/`mins`/`minutes` variants) to scale exercise count, sets, and rest periods appropriately.
  - Filters exercises by available equipment, user exclusions, impact limits, and reported joint/injury constraints without making medical safety claims.
- **Structured Exercise Alternatives**: `GET /api/workout/alternatives` and `POST /api/workout/alternatives/substitute` let users inspect equipment- and restriction-compatible alternatives with movement rationale and embedded video demonstrations, updating the active plan only upon explicit confirmation.
- **Active Workout Session Tracking**:
  - Idempotent set recording keyed by `(session_id, exercise_name, set_number)` with database uniqueness enforcement.
  - Preserves explicit `0` repetitions and keeps omitted optional weights distinct (`NULL`) from `0 kg`.
  - Enforces session ownership and status transitions (`in_progress` vs `completed`), rest countdown timers, and form demonstration embeds.
- **Adaptive Progression Engine (`progression_engine.py`)**:
  - Evaluates completed sessions, set completion rates, logged weights (excluding missing weights), and consecutive same-muscle frequency using deterministic rules.
  - Generates structured progression or volume-review recommendations (`workout_recommendations` table) requiring explicit user decision (`accept`, `keep`, or `reject`); active plans are updated only upon acceptance.
- **Nutrition Guidance & Persistence**:
  - Computes and persists Mifflin-St Jeor BMR, TDEE estimates, calorie targets, macro grams (protein, carbs, fats matching total calories), hydration targets, and dietary meal templates (`vegetarian`, `non-vegetarian`, `vegan`, `eggetarian`) with safe calorie/carbohydrate floors.
  - Explicitly distinguishes calculated estimates from measured intake data.
- **Progress Tracking & Insights**:
  - Interactive Recharts visualizations for body-weight trends, weekly consistency, and body circumference measurements.
  - Derives measured weight trends, 28-day workout consistency, weekly weighted training volume, and personal records (requiring 2+ weighted sessions), showing clear insufficient-history notices when data is sparse.
- **AI Fitness Coach**: Context-aware chat grounded in user profile, restrictions, active plan, session history, completed sets, and progress measurements, with prompt-injection and off-topic guardrails.
- **Isolated Admin Portal (`/admin/login`, `/admin`)**: Separate administrator session token (`is_admin_portal`), overview KPIs, searchable/filterable activity logs, user management, and JSON log export.
- **Serverless-Compatible Rate Limiting (`rate_limit.py`)**: Protects login, registration, AI Coach chat, and workout/nutrition generation using Upstash Redis REST (when configured) or a shared SQL `rate_limits` table across Vercel instances.

---

## Technology Stack

- **Frontend**: React 19, Vite 8, JavaScript (JSX), Tailwind CSS 4 (`@tailwindcss/vite`), React Router 7, Recharts, Framer Motion, Lucide React
- **Backend**: Python 3.12+, FastAPI, Pydantic v2, PyJWT, bcrypt, httpx, pg8000 (PostgreSQL), sqlite3
- **Testing & Linting**: `pytest`, `vitest`, `@testing-library/react`, `jsdom`, `oxlint`
- **Deployment**: Vercel (`vercel.json` routing `/api/*` to `api/index.py` and SPA routes to `index.html`)

---

## Project Structure

```text
Fitness app/
├── api/
│   ├── index.py                  # FastAPI entrypoint, CORS, exception handlers, /api router
│   ├── auth.py                   # JWT validation, bcrypt hashing, admin checks
│   ├── database.py               # PostgreSQL / SQLite connection management & schema migrations (1–6)
│   ├── rate_limit.py             # Shared SQL & optional Upstash Redis REST rate limiting
│   ├── ai_engine.py              # Workout/nutrition generation, duration scaling, AI Coach
│   ├── ai_schemas.py             # Strict Pydantic plan validation & sanitization
│   ├── ai_observability.py       # Sanitized AI request latency & fallback telemetry
│   ├── exercise_catalog.py       # Exercise metadata, safety filtering, alternatives matching
│   ├── exercise_videos.py        # Exercise demonstration video directory & matching
│   ├── progression_engine.py     # Deterministic progression analysis & recommendation workflow
│   ├── requirements.txt          # Python backend dependencies
│   └── routes/
│       ├── auth_routes.py        # Register, login, /me, account deletion
│       ├── onboarding_routes.py  # 5-step onboarding & profile updates
│       ├── workout_routes.py     # Plans, alternatives, sessions, sets, stats, recommendations
│       ├── progress_routes.py    # Measurements, summary, insights
│       ├── ai_routes.py          # AI Coach chat, history, nutrition generation/retrieval
│       └── admin_routes.py       # Isolated Admin Portal auth, overview, logs, user roles
├── src/
│   ├── App.jsx                   # Route-level code splitting & ProtectedRoute/PublicRoute guards
│   ├── AuthContext.jsx           # Customer authentication & shared profile context
│   ├── api.js                    # Centralized fetch client (coalescing, AbortSignal, error handling)
│   ├── index.css                 # Tailwind CSS 4 setup, accessible focus-visible & reduced motion
│   ├── components/
│   │   └── Layout.jsx            # Desktop sidebar, mobile bottom nav, More dialog, skip link
│   ├── pages/
│   │   ├── Landing.jsx, Auth.jsx, Onboarding.jsx, Dashboard.jsx
│   │   ├── WorkoutPlan.jsx, ActiveWorkout.jsx, Progress.jsx
│   │   ├── AICoach.jsx, Nutrition.jsx, Profile.jsx
│   │   └── AdminLogin.jsx, Admin.jsx
│   └── utils/
│       ├── date.js               # Shared UTC parsing, formatting, 7-day bounds, chart label helpers
│       └── workoutSet.js         # Set rep/weight validation preserving explicit zero reps
├── tests/                        # Backend pytest suites (Phases 2–5)
├── tests_frontend/               # Frontend Vitest & React Testing Library tests
├── test_fastapi.py               # End-to-end FastAPI workflow smoke script
├── package.json                  # Frontend scripts & Vite/Vitest config
├── vite.config.js                # Vite build chunking & Vitest configuration
├── vercel.json                   # Vercel API + SPA rewrite rules
└── .env.example                  # Documented environment variable template
```

---

## Environment Variables

Copy `.env.example` to `.env` for local development or configure in Vercel Project Settings:

| Variable | Required | Description |
|---|---|---|
| `JWT_SECRET` | **Production** | Random secret (`>= 32` characters, e.g. `openssl rand -hex 32`). Rotating invalidates active tokens. Local dev generates an ephemeral secret with a startup warning if unset. |
| `DATABASE_URL` | Production | PostgreSQL connection URL (`DATABASE_URL`, `POSTGRES_URL`, or `SUPABASE_DB_URL`). Local dev uses SQLite (`DATABASE_PATH`, defaulting to `fitness.db`) when unset. |
| `ALLOWED_ORIGINS` | Recommended | Comma-separated allowed CORS origins (defaults to local Vite ports and deployed app origin when unset). |
| `GEMINI_API_KEY` | Optional | Google Gemini API key. If omitted or unavailable, deterministic workout/nutrition/chat fallbacks are used cleanly. |
| `ADMIN_EMAILS` | Optional | Comma-separated list of admin email addresses granted admin privileges. |
| `ADMIN_PASSWORD` | Optional | Dedicated credential for `/admin/login`. Must be set in env if using dedicated admin-env login. |
| `UPSTASH_REDIS_REST_URL` / `UPSTASH_REDIS_REST_TOKEN` | Optional | Enables Redis-backed rate limiting; falls back automatically to the shared `rate_limits` database table when unset. |
| `RATE_LIMIT_ENABLED` | Optional | Defaults to `true`; set to `false` only if intentionally bypassing throttling locally. |

---

## Local Setup & Commands

### 1. Backend Setup
```bash
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# Install dependencies:
pip install -r api/requirements.txt

# Start FastAPI server on http://localhost:5000
uvicorn api.index:app --host 0.0.0.0 --port 5000 --reload
```

### 2. Frontend Setup
```bash
npm install
# Start Vite dev server on http://localhost:5173 (proxies /api -> localhost:5000)
npm run dev
```

### 3. Testing, Linting & Production Build
```bash
# Backend unit & integration tests (pytest)
.\.venv\Scripts\python.exe -m pytest tests/ -v

# FastAPI end-to-end smoke script
.\.venv\Scripts\python.exe test_fastapi.py

# Frontend unit & component tests (Vitest + React Testing Library)
npm test

# Frontend linter (oxlint)
npm run lint

# Production bundle build
npm run build
```

---

## Known Limitations

- **Clinical & Medical Scope**: Exercise filtering, safety notes, and nutrition calculations provide educational fitness guidance only and do not constitute medical diagnosis, rehabilitation, or clinical dietetic care.
- **Serverless Database Connections**: Vercel serverless functions rely on an external PostgreSQL (`DATABASE_URL`) for persistence across cold starts; SQLite fallback (`fitness.db` or `/tmp`) is intended for local development and tests only.
- **External Demo Videos**: Curated exercise demonstration links rely on third-party YouTube availability for embedded playback.
- **Live E2E Browser Automation**: Frontend tests verify component rendering, form validation, routing, state updates, and mocked API integration in `jsdom`; live cross-device browser visual checks require running the dev/preview server interactively.
