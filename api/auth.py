from __future__ import annotations
import os
import datetime
import bcrypt
import jwt
from fastapi import HTTPException, Security, Depends, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from database import get_connection

JWT_SECRET = os.environ.get("JWT_SECRET", "228140238f218d0dcc7df396e944a63223feceaf4afe9519d10cad343b13fcb6")
security = HTTPBearer(auto_error=False)


def get_admin_emails() -> set[str]:
    raw = os.environ.get("ADMIN_EMAILS", "")
    emails = {e.strip().lower() for e in raw.split(",") if e.strip()}
    single = (os.environ.get("ADMIN_EMAIL") or "").strip().lower()
    if single:
        emails.add(single)
    return emails


def get_admin_password() -> str | None:
    pwd = (os.environ.get("ADMIN_PASSWORD") or "").strip()
    return pwd if pwd else None


def is_user_admin(user: dict | None) -> bool:
    if not user:
        return False
    if (user.get("role") or "").lower() == "admin":
        return True
    email = (user.get("email") or "").strip().lower()
    return bool(email and email in get_admin_emails())


def hash_password(password: str) -> str:
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(password.encode('utf-8'), salt).decode('utf-8')


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(plain_password.encode('utf-8'), hashed_password.encode('utf-8'))
    except Exception:
        return False


def create_access_token(user_id: str, email: str, is_admin_portal: bool = False) -> str:
    payload = {
        "id": user_id,
        "email": email,
        "is_admin_portal": is_admin_portal,
        "exp": datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=30),
        "iat": datetime.datetime.now(datetime.timezone.utc),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Security(security)
) -> dict:
    if not credentials or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Access token required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = credentials.credentials
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
        user_id = payload.get("id")
        if not user_id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token payload",
            )
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has expired",
        )
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token",
        )

    # Support dedicated env-based admin portal session without requiring a customer row
    if payload.get("is_admin_portal"):
        email = (payload.get("email") or "").strip().lower()
        if email and email in get_admin_emails():
            return {
                "id": user_id,
                "email": email,
                "full_name": "Administrator",
                "role": "admin",
                "is_admin": True,
                "onboarding_completed": 1,
            }

    conn = get_connection()
    try:
        user = conn.execute(
            "SELECT id, email, full_name, role, onboarding_completed FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if not user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found",
            )
        user_dict = dict(user)
        user_dict["is_admin"] = is_user_admin(user_dict)
        return user_dict
    finally:
        conn.close()


async def require_admin(current_user: dict = Depends(get_current_user)) -> dict:
    if not current_user.get("is_admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required",
        )
    return current_user
