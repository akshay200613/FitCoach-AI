from __future__ import annotations
import os
import ssl
import uuid
import json
import time
import queue
import sqlite3
import threading
import urllib.parse
from pathlib import Path

def get_postgres_url() -> str | None:
    for key in (
        "DATABASE_URL",
        "POSTGRES_URL",
        "POSTGRES_PRISMA_URL",
        "POSTGRES_URL_NON_POOLING",
        "POSTGRES_DATABASE_URL",
        "SUPABASE_DB_URL",
    ):
        val = (os.environ.get(key) or "").strip().strip('"').strip("'")
        if val.startswith("postgres://") or val.startswith("postgresql://"):
            return val
    return None

def get_db_path() -> str:
    # On Vercel / serverless environments without Postgres, only /tmp is writable
    if os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        return "/tmp/fitness.db"

    explicit_path = os.environ.get("DATABASE_PATH")
    if explicit_path:
        return explicit_path

    root_db = Path(__file__).resolve().parent.parent / "fitness.db"
    return str(root_db)

DB_PATH = get_db_path()

class DictCursorWrapper:
    def __init__(self, cursor, is_postgres: bool = False):
        self._cursor = cursor
        self._is_postgres = is_postgres

    def _to_dict(self, row):
        if row is None:
            return None
        if not self._is_postgres:
            return dict(row)
        if not self._cursor.description:
            return {}
        cols = [desc[0] for desc in self._cursor.description]
        return dict(zip(cols, row))

    def fetchone(self):
        row = self._cursor.fetchone()
        return self._to_dict(row)

    def fetchall(self):
        rows = self._cursor.fetchall()
        if not self._is_postgres:
            return [dict(r) for r in rows]
        if not self._cursor.description:
            return []
        cols = [desc[0] for desc in self._cursor.description]
        return [dict(zip(cols, r)) for r in rows]


class DBConnectionWrapper:
    def __init__(self, conn, is_postgres: bool = False):
        self._conn = conn
        self._is_postgres = is_postgres
        self._broken = False
        self._closed = False

    def execute(self, sql: str, params: tuple = ()):
        if self._is_postgres:
            # Convert SQLite '?' placeholders to DB-API '%s'
            pg_sql = sql.replace("?", "%s")
            try:
                cur = self._conn.cursor()
                cur.execute(pg_sql, params)
                return DictCursorWrapper(cur, is_postgres=True)
            except Exception:
                self._broken = True
                raise
        else:
            cur = self._conn.execute(sql, params)
            return DictCursorWrapper(cur, is_postgres=False)

    def executescript(self, script: str):
        if self._is_postgres:
            try:
                cur = self._conn.cursor()
                for stmt in script.split(";"):
                    s = stmt.strip()
                    if s:
                        cur.execute(s)
            except Exception:
                self._broken = True
                raise
        else:
            self._conn.executescript(script)

    def commit(self):
        try:
            self._conn.commit()
        except Exception:
            self._broken = True
            raise

    def rollback(self):
        try:
            self._conn.rollback()
        except Exception:
            self._broken = True

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self._is_postgres and not self._broken:
            try:
                self._conn.rollback()
                _pg_pool.put_nowait((self._conn, time.monotonic()))
                return
            except Exception:
                pass
        try:
            self._conn.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type is not None:
            self.rollback()
        else:
            self.commit()


_pg_pool: queue.LifoQueue = queue.LifoQueue(maxsize=6)


def _create_raw_postgres(pg_url: str):
    import pg8000.dbapi

    parsed = urllib.parse.urlparse(pg_url)
    user = urllib.parse.unquote(parsed.username or "")
    password = urllib.parse.unquote(parsed.password or "")
    host = parsed.hostname or "localhost"
    port = parsed.port or 5432
    database = (parsed.path or "/postgres").lstrip("/")
    query = urllib.parse.parse_qs(parsed.query)
    sslmode = (query.get("sslmode") or [""])[0].lower()

    ssl_context = None
    if sslmode in ("require", "verify-ca", "verify-full") or (
        host not in ("localhost", "127.0.0.1") and sslmode != "disable"
    ):
        ssl_context = ssl.create_default_context()
        if sslmode in ("require", ""):
            ssl_context.check_hostname = False
            ssl_context.verify_mode = ssl.CERT_NONE

    return pg8000.dbapi.connect(
        user=user,
        password=password,
        host=host,
        port=port,
        database=database,
        ssl_context=ssl_context,
        timeout=15,
    )


def _connect_postgres(pg_url: str) -> DBConnectionWrapper:
    while not _pg_pool.empty():
        try:
            raw_conn, last_used = _pg_pool.get_nowait()
        except queue.Empty:
            break
        try:
            if time.monotonic() - last_used > 10.0:
                cur = raw_conn.cursor()
                cur.execute("SELECT 1")
                raw_conn.rollback()
            return DBConnectionWrapper(raw_conn, is_postgres=True)
        except Exception:
            try:
                raw_conn.close()
            except Exception:
                pass

    raw_conn = _create_raw_postgres(pg_url)
    return DBConnectionWrapper(raw_conn, is_postgres=True)


def get_connection() -> DBConnectionWrapper:
    pg_url = get_postgres_url()
    if pg_url:
        try:
            return _connect_postgres(pg_url)
        except Exception:
            # Retry once after a brief pause in case of a busy pooler
            time.sleep(0.25)
            try:
                return DBConnectionWrapper(_create_raw_postgres(pg_url), is_postgres=True)
            except Exception as e2:
                print(f"PostgreSQL connection error: {e2}")
                raise

    conn = sqlite3.connect(DB_PATH, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 10000;")
    try:
        conn.execute("PRAGMA journal_mode = WAL;")
    except Exception:
        pass
    return DBConnectionWrapper(conn, is_postgres=False)


_db_initialized = False
_init_lock = threading.Lock()
_last_db_error: str | None = None

def get_last_db_error() -> str | None:
    return _last_db_error

def init_db(raise_on_error: bool = False):
    global _db_initialized, _last_db_error
    if _db_initialized:
        return

    with _init_lock:
        if _db_initialized:
            return

        pg_url = get_postgres_url()
        ts_type = "TIMESTAMP" if pg_url else "DATETIME"
        conn = None
        try:
            conn = get_connection()
            if pg_url:
                try:
                    check = conn.execute(
                        """
                        SELECT
                            to_regclass('public.users') IS NOT NULL AS has_users,
                            to_regclass('public.activity_logs') IS NOT NULL AS has_logs,
                            EXISTS (
                                SELECT 1 FROM information_schema.columns
                                WHERE table_schema = 'public' AND table_name = 'users' AND column_name = 'role'
                            ) AS has_role
                        """
                    ).fetchone()
                    if check and check.get("has_users") and check.get("has_logs") and check.get("has_role"):
                        _db_initialized = True
                        _last_db_error = None
                        return
                except Exception:
                    conn.rollback()
            with conn:
                conn.executescript(f"""
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                email TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL,
                full_name TEXT NOT NULL,
                role TEXT DEFAULT 'user',
                created_at {ts_type} DEFAULT CURRENT_TIMESTAMP,
                updated_at {ts_type} DEFAULT CURRENT_TIMESTAMP,
                onboarding_completed INTEGER DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS user_profiles (
                id TEXT PRIMARY KEY,
                user_id TEXT UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,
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
                created_at {ts_type} DEFAULT CURRENT_TIMESTAMP,
                updated_at {ts_type} DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS health_profiles (
                id TEXT PRIMARY KEY,
                user_id TEXT UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                medical_conditions TEXT DEFAULT '',
                injuries TEXT DEFAULT '',
                joint_pain TEXT DEFAULT '',
                exercises_to_avoid TEXT DEFAULT '',
                physically_active INTEGER DEFAULT 0,
                additional_info TEXT DEFAULT '',
                created_at {ts_type} DEFAULT CURRENT_TIMESTAMP,
                updated_at {ts_type} DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS fitness_goals (
                id TEXT PRIMARY KEY,
                user_id TEXT UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                primary_goal TEXT NOT NULL,
                secondary_goal TEXT,
                target_timeline TEXT,
                created_at {ts_type} DEFAULT CURRENT_TIMESTAMP,
                updated_at {ts_type} DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS workout_plans (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                plan_name TEXT NOT NULL,
                plan_data TEXT NOT NULL,
                is_active INTEGER DEFAULT 1,
                created_at {ts_type} DEFAULT CURRENT_TIMESTAMP,
                updated_at {ts_type} DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS workout_sessions (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                plan_id TEXT REFERENCES workout_plans(id) ON DELETE SET NULL,
                day_name TEXT NOT NULL,
                workout_name TEXT NOT NULL,
                started_at {ts_type} DEFAULT CURRENT_TIMESTAMP,
                completed_at {ts_type},
                total_duration_minutes INTEGER,
                status TEXT DEFAULT 'in_progress'
            );

            CREATE TABLE IF NOT EXISTS completed_sets (
                id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL REFERENCES workout_sessions(id) ON DELETE CASCADE,
                exercise_name TEXT NOT NULL,
                set_number INTEGER NOT NULL,
                reps INTEGER,
                weight_kg REAL,
                completed INTEGER DEFAULT 1,
                skipped INTEGER DEFAULT 0,
                created_at {ts_type} DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS progress_measurements (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                weight_kg REAL,
                waist_cm REAL,
                chest_cm REAL,
                arm_cm REAL,
                thigh_cm REAL,
                hip_cm REAL,
                notes TEXT,
                measured_at {ts_type} DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS nutrition_profiles (
                id TEXT PRIMARY KEY,
                user_id TEXT UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                diet_preference TEXT DEFAULT 'non-vegetarian',
                daily_calories REAL,
                protein_g REAL,
                carbs_g REAL,
                fats_g REAL,
                water_ml REAL,
                meal_plan TEXT DEFAULT '[]',
                created_at {ts_type} DEFAULT CURRENT_TIMESTAMP,
                updated_at {ts_type} DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS ai_conversations (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at {ts_type} DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS activity_logs (
                id TEXT PRIMARY KEY,
                user_id TEXT,
                user_email TEXT DEFAULT '',
                user_name TEXT DEFAULT '',
                action TEXT NOT NULL,
                category TEXT NOT NULL,
                details TEXT DEFAULT '',
                created_at {ts_type} DEFAULT CURRENT_TIMESTAMP
            );

            CREATE INDEX IF NOT EXISTS idx_sessions_user ON workout_sessions(user_id);
            CREATE INDEX IF NOT EXISTS idx_sets_session ON completed_sets(session_id);
            CREATE INDEX IF NOT EXISTS idx_progress_user ON progress_measurements(user_id);
            CREATE INDEX IF NOT EXISTS idx_ai_conv_user ON ai_conversations(user_id);
            CREATE INDEX IF NOT EXISTS idx_activity_created ON activity_logs(created_at);
            CREATE INDEX IF NOT EXISTS idx_activity_user ON activity_logs(user_id);
            """)
            # Safe migration for existing databases missing 'role' column on users
            try:
                if pg_url:
                    conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS role TEXT DEFAULT 'user'")
                else:
                    cols = [r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()]
                    if "role" not in cols:
                        conn.execute("ALTER TABLE users ADD COLUMN role TEXT DEFAULT 'user'")
            except Exception:
                pass
            _db_initialized = True
            _last_db_error = None
        except Exception as e:
            _last_db_error = f"{type(e).__name__}: {e}"
            print(f"Database init error: {_last_db_error}")
            if raise_on_error:
                raise
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass


def log_activity(
    user_id: str | None,
    action: str,
    category: str,
    details: str | dict = "",
    user_email: str | None = None,
    user_name: str | None = None,
    conn: DBConnectionWrapper | None = None,
):
    """Record a user or system action in activity_logs without interrupting the caller."""
    owns_conn = conn is None
    try:
        details_str = json.dumps(details) if isinstance(details, dict) else str(details or "")
        if owns_conn:
            conn = get_connection()
        try:
            if user_id and (user_email is None or user_name is None):
                u = conn.execute(
                    "SELECT email, full_name FROM users WHERE id = ?", (user_id,)
                ).fetchone()
                if u:
                    user_email = user_email or u.get("email", "")
                    user_name = user_name or u.get("full_name", "")
            with conn:
                conn.execute(
                    """INSERT INTO activity_logs (id, user_id, user_email, user_name, action, category, details)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        str(uuid.uuid4()),
                        user_id,
                        user_email or "",
                        user_name or "",
                        action,
                        category,
                        details_str,
                    ),
                )
        finally:
            if owns_conn and conn is not None:
                conn.close()
    except Exception as e:
        print(f"Activity log error: {e}")


# Attempt initialization on import without crashing serverless startup
init_db(raise_on_error=False)
