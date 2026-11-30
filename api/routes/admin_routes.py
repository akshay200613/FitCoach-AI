from fastapi import APIRouter, HTTPException, Depends, Query
from pydantic import BaseModel
from database import get_connection, log_activity
from auth import (
    require_admin,
    verify_password,
    create_access_token,
    is_user_admin,
    get_admin_emails,
    get_admin_password,
)

router = APIRouter(prefix="/admin", tags=["admin"])

class AdminLoginRequest(BaseModel):
    email: str
    password: str

class UpdateRoleRequest(BaseModel):
    role: str

@router.post("/login")
def admin_login(body: AdminLoginRequest):
    clean_email = body.email.lower().strip()
    if not clean_email or not body.password:
        raise HTTPException(status_code=400, detail="Email and password are required")

    env_admin_emails = get_admin_emails()
    env_admin_password = get_admin_password()

    # 1. Check dedicated ADMIN_EMAILS + ADMIN_PASSWORD from environment
    if clean_email in env_admin_emails and env_admin_password and body.password == env_admin_password:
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
    conn = get_connection()
    try:
        user = conn.execute("SELECT * FROM users WHERE email = ?", (clean_email,)).fetchone()
        if not user or not verify_password(body.password, user["password"]):
            raise HTTPException(status_code=401, detail="Invalid admin credentials")

        user_dict = dict(user)
        if not is_user_admin(user_dict):
            raise HTTPException(status_code=403, detail="This account does not have admin privileges")

        token = create_access_token(user["id"], user["email"], is_admin_portal=True)
        log_activity(user["id"], "ADMIN_PORTAL_LOGIN", "auth", "Signed in to Admin Portal", user["email"], user["full_name"])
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
    finally:
        conn.close()

@router.get("/me")
def get_admin_me(admin_user: dict = Depends(require_admin)):
    return {"admin": admin_user}

@router.get("/overview")
def get_admin_overview(admin_user: dict = Depends(require_admin)):
    conn = get_connection()
    try:
        total_users = conn.execute("SELECT COUNT(*) as cnt FROM users").fetchone()["cnt"]
        onboarded_users = conn.execute("SELECT COUNT(*) as cnt FROM users WHERE onboarding_completed = 1").fetchone()["cnt"]
        total_plans = conn.execute("SELECT COUNT(*) as cnt FROM workout_plans").fetchone()["cnt"]
        total_sessions = conn.execute("SELECT COUNT(*) as cnt FROM workout_sessions").fetchone()["cnt"]
        completed_sessions = conn.execute("SELECT COUNT(*) as cnt FROM workout_sessions WHERE status = 'completed'").fetchone()["cnt"]
        total_sets = conn.execute("SELECT COUNT(*) as cnt FROM completed_sets WHERE completed = 1").fetchone()["cnt"]
        total_measurements = conn.execute("SELECT COUNT(*) as cnt FROM progress_measurements").fetchone()["cnt"]
        total_ai_messages = conn.execute("SELECT COUNT(*) as cnt FROM ai_conversations WHERE role = 'user'").fetchone()["cnt"]
        total_actions = conn.execute("SELECT COUNT(*) as cnt FROM activity_logs").fetchone()["cnt"]

        cat_rows = conn.execute(
            "SELECT category, COUNT(*) as count FROM activity_logs GROUP BY category ORDER BY count DESC"
        ).fetchall()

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
    category: str | None = Query(default=None),
    user_id: str | None = Query(default=None),
    search: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    admin_user: dict = Depends(require_admin),
):
    conn = get_connection()
    try:
        conditions = []
        params = []

        if category and category.lower() != "all":
            conditions.append("category = ?")
            params.append(category.lower())

        if user_id:
            conditions.append("user_id = ?")
            params.append(user_id)

        if search and search.strip():
            term = f"%{search.strip().lower()}%"
            conditions.append(
                "(LOWER(user_email) LIKE ? OR LOWER(user_name) LIKE ? OR LOWER(action) LIKE ? OR LOWER(details) LIKE ?)"
            )
            params.extend([term, term, term, term])

        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

        total = conn.execute(
            f"SELECT COUNT(*) as cnt FROM activity_logs {where_clause}",
            tuple(params),
        ).fetchone()["cnt"]

        rows = conn.execute(
            f"""SELECT id, user_id, user_email, user_name, action, category, details, created_at
                FROM activity_logs {where_clause}
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?""",
            tuple(params + [limit, offset]),
        ).fetchall()

        return {
            "actions": rows,
            "total": total,
            "limit": limit,
            "offset": offset,
        }
    finally:
        conn.close()

@router.get("/users")
def get_admin_users(admin_user: dict = Depends(require_admin)):
    conn = get_connection()
    try:
        users = conn.execute(
            "SELECT id, email, full_name, role, onboarding_completed, created_at, updated_at FROM users ORDER BY created_at DESC"
        ).fetchall()

        sessions = conn.execute(
            "SELECT user_id, COUNT(*) as cnt FROM workout_sessions WHERE status = 'completed' GROUP BY user_id"
        ).fetchall()
        session_map = {r["user_id"]: r["cnt"] for r in sessions}

        plans = conn.execute(
            "SELECT user_id, COUNT(*) as cnt FROM workout_plans GROUP BY user_id"
        ).fetchall()
        plan_map = {r["user_id"]: r["cnt"] for r in plans}

        actions = conn.execute(
            "SELECT user_id, COUNT(*) as cnt, MAX(created_at) as last_action_at FROM activity_logs WHERE user_id IS NOT NULL GROUP BY user_id"
        ).fetchall()
        action_map = {r["user_id"]: r for r in actions}

        goals = conn.execute("SELECT user_id, primary_goal FROM fitness_goals").fetchall()
        goal_map = {r["user_id"]: r["primary_goal"] for r in goals}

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
        )
        return {"message": f"User role updated to {new_role}", "role": new_role}
    finally:
        conn.close()
