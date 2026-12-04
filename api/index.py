import os
import sys
import logging
import datetime
from pathlib import Path
from dotenv import load_dotenv

# Ensure api/ directory is on sys.path for both Vercel (/var/task/index.py) and local (uvicorn api.index:app)
_API_DIR = str(Path(__file__).resolve().parent)
if _API_DIR not in sys.path:
    sys.path.insert(0, _API_DIR)

# Load environment variables
load_dotenv()

from fastapi import FastAPI, APIRouter, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from fastapi.exceptions import RequestValidationError

from database import get_postgres_url, init_db, get_last_db_error
from routes import auth_routes, onboarding_routes, workout_routes, progress_routes, ai_routes, admin_routes

logger = logging.getLogger("fitcoach.api")

_DEFAULT_DEV_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
]


def get_allowed_origins() -> list[str]:
    """Build explicit CORS allowed origins from ALLOWED_ORIGINS and Vercel host env vars."""
    raw = (os.environ.get("ALLOWED_ORIGINS") or "").strip()
    origins: list[str] = []
    if raw:
        for item in raw.split(","):
            origin = item.strip().rstrip("/")
            if origin and origin != "*":
                origins.append(origin)
        if origins:
            return list(dict.fromkeys(origins))

    origins.extend(_DEFAULT_DEV_ORIGINS)
    deployed_default = "https://fit-coach-ai-avvo.vercel.app"
    origins.append(deployed_default)

    for env_key in ("VERCEL_URL", "VERCEL_BRANCH_URL", "VERCEL_PROJECT_PRODUCTION_URL"):
        host = (os.environ.get(env_key) or "").strip().rstrip("/")
        if host:
            if not host.startswith(("http://", "https://")):
                host = f"https://{host}"
            origins.append(host)

    return list(dict.fromkeys(origins))


app = FastAPI(
    title="FitCoach AI API",
    description="FastAPI Backend for FitCoach AI",
    version="2.0.0",
)

# Restrict CORS to configured frontend origins; auth uses Bearer tokens (no cross-site cookies)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_allowed_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": exc.detail, "detail": exc.detail},
        headers=getattr(exc, "headers", None),
    )

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    errors = exc.errors()
    sanitized_errors = [
        {
            "loc": err.get("loc", []),
            "msg": err.get("msg", "Invalid value"),
            "type": err.get("type", "value_error"),
        }
        for err in errors
    ]
    if sanitized_errors:
        first = sanitized_errors[0]
        loc_parts = [str(p) for p in first.get("loc", []) if p != "body"]
        field_prefix = f"{'.'.join(loc_parts)}: " if loc_parts else ""
        msg = f"{field_prefix}{first.get('msg', 'Invalid request data')}"
    else:
        msg = "Invalid request data"
    return JSONResponse(
        status_code=422,
        content={"error": msg, "detail": sanitized_errors},
    )

@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={
            "error": "Internal server error",
            "detail": "Internal server error",
        },
    )

# API Router with /api prefix (matches frontend fetch calls)
api_router = APIRouter(prefix="/api")

@api_router.get("/health")
def api_health():
    init_db(raise_on_error=False)
    err = get_last_db_error()
    if err:
        logger.error("Health check degraded: %s", err)
    return {
        "status": "OK" if not err else "DEGRADED",
        "framework": "FastAPI",
        "database": "postgresql" if get_postgres_url() else "sqlite",
        "db_connected": err is None,
        "db_error": "Database connection unavailable" if err else None,
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }

api_router.include_router(auth_routes.router)
api_router.include_router(onboarding_routes.router)
api_router.include_router(workout_routes.router)
api_router.include_router(progress_routes.router)
api_router.include_router(ai_routes.router)
api_router.include_router(admin_routes.router)

app.include_router(api_router)

# Also support top-level /health
@app.get("/health")
def health():
    return {
        "status": "OK",
        "framework": "FastAPI",
        "database": "postgresql" if get_postgres_url() else "sqlite",
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }

# Local static serving for production build if dist exists
client_dist = Path(__file__).resolve().parent.parent / "dist"
if client_dist.exists() and (client_dist / "index.html").exists():
    app.mount("/assets", StaticFiles(directory=str(client_dist / "assets")), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path.startswith("api"):
            return JSONResponse(status_code=404, content={"error": "Not found"})
        file_path = client_dist / full_path
        if file_path.is_file():
            return FileResponse(str(file_path))
        return FileResponse(str(client_dist / "index.html"))

if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 5000))
    uvicorn.run("api.index:app", host="0.0.0.0", port=port, reload=True)
