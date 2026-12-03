from __future__ import annotations
import os
import hmac
import secrets
import logging
import datetime
import bcrypt
import jwt
from fastapi import HTTPException, Security, Depends, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from database import get_connection

logger = logging.getLogger("fitcoach.auth")

_PLACEHOLDER_SECRETS = {
    "your_jwt_secret_key_here",
    "changeme",
    "secret",
    "jwt_secret",
    "default",
}
_MIN_SECRET_LENGTH = 32
_DEV_JWT_SECRET: str | None = None


def _is_production_env() -> bool:
    env_name = (os.environ.get("ENVIRONMENT") or os.environ.get("ENV") or "").strip().lower()
    return bool(
        os.environ.get("VERCEL")
        or os.environ.get("VERCEL_ENV")
        or os.environ.get("AWS_LAMBDA_FUNCTION_NAME")
        or env_name == "production"
    )


def _validate_jwt_secret(secret: str) -> None:
    if not secret or secret.lower() in _PLACEHOLDER_SECRETS:
        raise RuntimeError(
            "Invalid JWT_SECRET configuration: placeholder or empty secret is not allowed."
        )
    if len(secret) < _MIN_SECRET_LENGTH:
        raise RuntimeError(
            f"Invalid JWT_SECRET configuration: secret must be at least {_MIN_SECRET_LENGTH} characters."
        )
    if len(set(secret)) < 8:
        raise RuntimeError(
            "Invalid JWT_SECRET configuration: secret has insufficient character variety."
        )


def resolve_jwt_secret() -> str:
    """Resolve and validate the signing secret for customer and admin JWTs."""
    global _DEV_JWT_SECRET
    raw = (os.environ.get("JWT_SECRET") or "").strip()

    if raw:
        _validate_jwt_secret(raw)
        return raw

    if _is_production_env():
        raise RuntimeError(
            "JWT_SECRET environment variable is required in production and cannot be empty."
        )

    if _DEV_JWT_SECRET is None:
        _DEV_JWT_SECRET = secrets.token_hex(32)
        logger.warning(
            "JWT_SECRET is not set; generated an ephemeral development secret for this process. "
            "Set JWT_SECRET in .env to persist sessions across restarts."
        )
    return _DEV_JWT_SECRET


JWT_SECRET = resolve_jwt_secret()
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
    if not pwd or pwd.lower() in {"your_admin_password_here", "changeme"}:
        return None
    return pwd


def verify_admin_password(provided_password: str, expected_password: str | None) -> bool:
    """Compare administrator passwords in constant time to prevent timing side-channels."""
    if not provided_password or not expected_password:
        return False
    return hmac.compare_digest(
        provided_password.encode("utf-8"),
        expected_password.encode("utf-8"),
    )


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
