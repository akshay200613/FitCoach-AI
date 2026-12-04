from __future__ import annotations
import logging
from fastapi import APIRouter, HTTPException, Depends, Request, status
from pydantic import BaseModel, Field
from database import get_connection, log_activity
from rate_limit import enforce_rate_limit
from auth import (
    require_admin,
    verify_password,
    create_access_token,
    is_user_admin,
    get_admin_emails,
    get_admin_password,
    verify_admin_password,
)

logger = logging.getLogger("fitcoach.admin")

router = APIRouter(prefix="/admin", tags=["admin"])

class AdminLoginRequest(BaseModel):
    email: str = Field(..., min_length=1, max_length=254)
    password: str = Field(..., min_length=1, max_length=256)

class UpdateRoleRequest(BaseModel):
    role: str = Field(..., min_length=1, max_length=32)

@router.post("/login")
def admin_login(body: AdminLoginRequest, request: Request):
    enforce_rate_limit(request, "auth_login")
    clean_email = body.email.lower().strip()
    if not clean_email or not body.password:
        raise HTTPException(status_code=400, detail="Email and password are required")

    env_admin_emails = get_admin_emails()
    env_admin_password = get_admin_password()

    # 1. Check dedicated ADMIN_EMAILS + ADMIN_PASSWORD from environment (constant-time)
    if clean_email in env_admin_emails and env_admin_password:
        if verify_admin_password(body.password, env_admin_password):
            token = create_access_token(f"admin:{clean_email}", clean_email, is_admin_portal=True)
            log_activity(None, "ADMIN_PORTAL_LOGIN", "auth", "Signed in to Admin Portal", clean_email, "Administrator")
            return {
                "token": token,
                "admin": {
                    "id": f"admin:{clean_email}",
                    "email": clean_email,
                    "full_name": "Administrator",
                    "role": "admin",
                    "is_admin": True,
                },
            }

    # 2. Otherwise check registered user account with admin privileges
    conn = None
    try:
        conn = get_connection()
        user = conn.execute("SELECT * FROM users WHERE email = ?", (clean_email,)).fetchone()
        if user and verify_password(body.password, user["password"]):
            user_dict = dict(user)
            if not is_user_admin(user_dict):
                raise HTTPException(status_code=403, detail="This account does not have admin privileges")

            token = create_access_token(user["id"], user["email"], is_admin_portal=True)
            log_activity(
                user["id"],
                "ADMIN_PORTAL_LOGIN",
                "auth",
                "Signed in to Admin Portal",
                user["email"],
                user["full_name"],
                conn=conn,
            )
            return {
                "token": token,
                "admin": {
                    "id": user["id"],
                    "email": user["email"],
                    "full_name": user["full_name"],
                    "role": "admin",
                    "is_admin": True,
                },
            }
    except HTTPException:
        raise
    except Exception:
        logger.exception("Admin login database lookup failed")
        if clean_email in env_admin_emails and not env_admin_password:
            raise HTTPException(
                status_code=400,
                detail="ADMIN_PASSWORD is not configured in Vercel environment variables. Please add ADMIN_PASSWORD in your Vercel Project Settings.",
            )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Service temporarily unavailable. Please try again later.",
        )
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    if clean_email in env_admin_emails and not env_admin_password:
        raise HTTPException(
            status_code=400,
            detail="ADMIN_PASSWORD is not configured in Vercel environment variables. Please set ADMIN_PASSWORD in your Vercel Project Settings.",
        )

    raise HTTPException(status_code=401, detail="Invalid admin credentials")


@router.get("/me")
def get_admin_me(admin_user: dict = Depends(require_admin)):
    return {"admin": admin_user}


@router.get("/overview")
def get_admin_overview(admin_user: dict = Depends(require_admin)):
    conn = get_connection()
    try:
        def safe_count(query: str, default: int = 0) -> int:
            try:
                row = conn.execute(query).fetchone()
                return int(row["cnt"]) if row and "cnt" in row else default
            except Exception as e:
                print(f"safe_count query error: {e}")
                return default

        total_users = safe_count("SELECT COUNT(*) as cnt FROM users")
        onboarded_users = safe_count("SELECT COUNT(*) as cnt FROM users WHERE onboarding_completed = 1")
        total_plans = safe_count("SELECT COUNT(*) as cnt FROM workout_plans")
        total_sessions = safe_count("SELECT COUNT(*) as cnt FROM workout_sessions")
        completed_sessions = safe_count("SELECT COUNT(*) as cnt FROM workout_sessions WHERE status = 'completed'")
        total_sets = safe_count("SELECT COUNT(*) as cnt FROM completed_sets WHERE completed = 1")
        total_measurements = safe_count("SELECT COUNT(*) as cnt FROM progress_measurements")
        total_ai_messages = safe_count("SELECT COUNT(*) as cnt FROM ai_conversations WHERE role = 'user'")
        total_actions = safe_count("SELECT COUNT(*) as cnt FROM activity_logs")

        cat_rows = []
        try:
            cat_rows = conn.execute(
                "SELECT category, COUNT(*) as count FROM activity_logs GROUP BY category ORDER BY count DESC"
            ).fetchall()
        except Exception as e:
            print(f"Activity logs categories count error: {e}")

        return {
            "stats": {
                "total_users": total_users,
                "onboarded_users": onboarded_users,
                "total_plans": total_plans,
                "total_sessions": total_sessions,
                "completed_sessions": completed_sessions,
                "total_sets": total_sets,
                "total_measurements": total_measurements,
                "total_ai_messages": total_ai_messages,
                "total_actions": total_actions,
            },
            "categories": cat_rows,
        }
    finally:
        conn.close()


@router.get("/actions")
def get_admin_actions(
    category: str | None = None,
    user_id: str | None = None,
    search: str | None = None,
    limit: int = 100,
    offset: int = 0,
    admin_user: dict = Depends(require_admin),
):
    cat_val = category if isinstance(category, str) else None
    uid_val = user_id if isinstance(user_id, str) else None
    search_val = search if isinstance(search, str) else None
    try:
        limit_val = max(1, min(int(limit), 500))
    except (ValueError, TypeError):
        limit_val = 100
    try:
        offset_val = max(0, int(offset))
    except (ValueError, TypeError):
        offset_val = 0

    conn = get_connection()
    try:
        conditions = []
        params = []

        if cat_val and cat_val.lower() != "all":
            conditions.append("category = ?")
            params.append(cat_val.lower())

        if uid_val and uid_val.strip():
            conditions.append("user_id = ?")
            params.append(uid_val.strip())

        if search_val and search_val.strip():
            term = f"%{search_val.strip().lower()}%"
            conditions.append(
                "(LOWER(user_email) LIKE ? OR LOWER(user_name) LIKE ? OR LOWER(action) LIKE ? OR LOWER(details) LIKE ?)"
            )
            params.extend([term, term, term, term])

        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

        total_row = conn.execute(
            f"SELECT COUNT(*) as cnt FROM activity_logs {where_clause}",
            tuple(params),
        ).fetchone()
        total = int(total_row["cnt"]) if total_row and "cnt" in total_row else 0

        rows = conn.execute(
            f"""SELECT id, user_id, user_email, user_name, action, category, details, created_at
                FROM activity_logs {where_clause}
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?""",
            tuple(params + [limit_val, offset_val]),
        ).fetchall()

        return {
            "actions": [dict(r) for r in rows],
            "total": total,
            "limit": limit_val,
            "offset": offset_val,
        }
    finally:
        conn.close()


@router.get("/users")
def get_admin_users(admin_user: dict = Depends(require_admin)):
    conn = get_connection()
    try:
        raw_users = conn.execute(
            "SELECT id, email, full_name, role, onboarding_completed, created_at, updated_at FROM users ORDER BY created_at DESC"
        ).fetchall()
        users = [dict(u) for u in raw_users]

        session_map = {}
        try:
            sessions = conn.execute(
                "SELECT user_id, COUNT(*) as cnt FROM workout_sessions WHERE status = 'completed' GROUP BY user_id"
            ).fetchall()
            session_map = {r["user_id"]: r["cnt"] for r in sessions}
        except Exception:
            pass

        plan_map = {}
        try:
            plans = conn.execute(
                "SELECT user_id, COUNT(*) as cnt FROM workout_plans GROUP BY user_id"
            ).fetchall()
            plan_map = {r["user_id"]: r["cnt"] for r in plans}
        except Exception:
            pass

        action_map = {}
        try:
            actions = conn.execute(
                "SELECT user_id, COUNT(*) as cnt, MAX(created_at) as last_action_at FROM activity_logs WHERE user_id IS NOT NULL GROUP BY user_id"
            ).fetchall()
            action_map = {r["user_id"]: r for r in actions}
        except Exception:
            pass

        goal_map = {}
        try:
            goals = conn.execute("SELECT user_id, primary_goal FROM fitness_goals").fetchall()
            goal_map = {r["user_id"]: r["primary_goal"] for r in goals}
        except Exception:
            pass

        for u in users:
            uid = u["id"]
            u["completed_workouts"] = session_map.get(uid, 0)
            u["plans_count"] = plan_map.get(uid, 0)
            u["actions_count"] = action_map.get(uid, {}).get("cnt", 0)
            u["last_action_at"] = action_map.get(uid, {}).get("last_action_at")
            u["primary_goal"] = goal_map.get(uid)

        return {"users": users}
    finally:
        conn.close()

@router.patch("/users/{target_user_id}/role")
def update_user_role(
    target_user_id: str,
    body: UpdateRoleRequest,
    admin_user: dict = Depends(require_admin),
):
    new_role = body.role.lower().strip()
    if new_role not in ("user", "admin"):
        raise HTTPException(status_code=400, detail="Role must be 'user' or 'admin'")

    if target_user_id == admin_user["id"] and new_role != "admin":
        raise HTTPException(status_code=400, detail="You cannot remove your own admin access")

    conn = get_connection()
    try:
        target = conn.execute("SELECT id, email, full_name FROM users WHERE id = ?", (target_user_id,)).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="User not found")

        with conn:
            conn.execute(
                "UPDATE users SET role = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (new_role, target_user_id),
            )

        log_activity(
            admin_user["id"],
            "ADMIN_ROLE_UPDATED",
            "auth",
            f"Changed {target['email']} role to {new_role}",
            admin_user.get("email"),
            admin_user.get("full_name"),
            conn=conn,
        )
        return {"message": f"User role updated to {new_role}", "role": new_role}
    finally:
        conn.close()
