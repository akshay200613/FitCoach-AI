from __future__ import annotations
import re
import uuid
import logging
from fastapi import APIRouter, HTTPException, Depends, Request, status
from pydantic import BaseModel, Field, field_validator
from database import get_connection, log_activity
from auth import hash_password, verify_password, create_access_token, get_current_user, is_user_admin, get_admin_emails
from rate_limit import enforce_rate_limit

logger = logging.getLogger("fitcoach.auth_routes")

_EMAIL_REGEX = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")

router = APIRouter(prefix="/auth", tags=["auth"])


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=6, max_length=128)
    full_name: str = Field(..., min_length=2, max_length=100)

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        clean = v.strip().lower()
        if not _EMAIL_REGEX.match(clean):
            raise ValueError("Valid email address is required")
        return clean

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, v: str) -> str:
        clean = v.strip()
        if len(clean) < 2:
            raise ValueError("Full name must be at least 2 characters")
        return clean


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=1, max_length=254)
    password: str = Field(..., min_length=1, max_length=256)

@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(body: RegisterRequest, request: Request):
    enforce_rate_limit(request, "auth_register")
    clean_email = body.email
    clean_name = body.full_name

    conn = get_connection()
    try:
        existing = conn.execute("SELECT id FROM users WHERE email = ?", (clean_email,)).fetchone()
        if existing:
            raise HTTPException(status_code=409, detail="Email already registered")

        user_count = conn.execute("SELECT COUNT(*) as cnt FROM users").fetchone()["cnt"]
        role = "admin" if (user_count == 0 or clean_email in get_admin_emails()) else "user"

        user_id = str(uuid.uuid4())
        hashed = hash_password(body.password)

        try:
            conn.execute(
                "INSERT INTO users (id, email, password, full_name, role) VALUES (?, ?, ?, ?, ?)",
                (user_id, clean_email, hashed, clean_name, role),
            )
            conn.commit()
        except Exception as exc:
            msg = str(exc).lower()
            if "unique" in msg or "duplicate" in msg or "integrity" in msg:
                raise HTTPException(status_code=409, detail="Email already registered")
            raise

        log_activity(
            user_id,
            "USER_REGISTERED",
            "auth",
            f"New account registered ({role})",
            clean_email,
            clean_name,
            conn=conn,
        )

        token = create_access_token(user_id, clean_email)
        user_payload = {
            "id": user_id,
            "email": clean_email,
            "full_name": clean_name,
            "role": role,
            "is_admin": role == "admin",
            "onboarding_completed": 0,
        }
        return {"token": token, "user": user_payload}
    finally:
        conn.close()

@router.post("/login")
def login(body: LoginRequest, request: Request):
    enforce_rate_limit(request, "auth_login")
    clean_email = (body.email or "").lower().strip()
    if not clean_email or not body.password:
        raise HTTPException(status_code=400, detail="Email and password are required")

    conn = None
    try:
        conn = get_connection()
        user = conn.execute("SELECT * FROM users WHERE email = ?", (clean_email,)).fetchone()
        if not user or not verify_password(body.password, user["password"]):
            raise HTTPException(status_code=401, detail="Invalid credentials")

        user_dict = dict(user)
        admin_flag = is_user_admin(user_dict)
        token = create_access_token(user["id"], user["email"])

        log_activity(
            user["id"],
            "USER_LOGIN",
            "auth",
            "Signed in to account",
            user["email"],
            user["full_name"],
            conn=conn,
        )

        return {
            "token": token,
            "user": {
                "id": user["id"],
                "email": user["email"],
                "full_name": user["full_name"],
                "role": "admin" if admin_flag else (user.get("role") or "user"),
                "is_admin": admin_flag,
                "onboarding_completed": user.get("onboarding_completed") or 0,
            }
        }
    except HTTPException:
        raise
    except Exception:
        logger.exception("Customer login failed due to an unexpected error")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Service temporarily unavailable. Please try again later.",
        )
    finally:
        if conn is not None:
            conn.close()

@router.get("/me")
def get_me(current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    conn = get_connection()
    try:
        user = conn.execute(
            "SELECT id, email, full_name, role, onboarding_completed, created_at FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")

        user_dict = dict(user)
        user_dict["is_admin"] = is_user_admin(user_dict)

        profile = conn.execute("SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
        health = conn.execute("SELECT * FROM health_profiles WHERE user_id = ?", (user_id,)).fetchone()
        goals = conn.execute("SELECT * FROM fitness_goals WHERE user_id = ?", (user_id,)).fetchone()

        return {
            "user": user_dict,
            "profile": profile,
            "health": health,
            "goals": goals,
        }
    finally:
        conn.close()

@router.delete("/account")
def delete_account(current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    user_email = current_user.get("email", "")
    user_name = current_user.get("full_name", "")
    conn = get_connection()
    try:
        with conn:
            conn.execute("DELETE FROM workout_recommendations WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM completed_sets WHERE session_id IN (SELECT id FROM workout_sessions WHERE user_id = ?)", (user_id,))
            conn.execute("DELETE FROM workout_sessions WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM workout_plans WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM progress_measurements WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM ai_conversations WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM nutrition_profiles WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM fitness_goals WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM health_profiles WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM user_profiles WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        log_activity(None, "ACCOUNT_DELETED", "auth", f"Deleted account ({user_email})", user_email, user_name, conn=conn)
        return {"message": "Account deleted successfully"}
    finally:
        conn.close()
