import os
import sys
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

app = FastAPI(
    title="FitCoach AI API",
    description="FastAPI Backend for FitCoach AI",
    version="2.0.0",
)

# Enable CORS for all origins (supports both Vercel domain and localhost)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": exc.detail, "detail": exc.detail},
    )

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    errors = exc.errors()
    msg = errors[0].get("msg", "Invalid request data") if errors else "Invalid request data"
    return JSONResponse(
        status_code=422,
        content={"error": msg, "detail": errors},
    )

@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    import traceback
    traceback.print_exc()
    err_str = str(exc) or "Internal server error"
    return JSONResponse(
        status_code=500,
        content={"error": err_str, "detail": err_str},
    )

# API Router with /api prefix (matches frontend fetch calls)
api_router = APIRouter(prefix="/api")

@api_router.get("/health")
def api_health():
    init_db(raise_on_error=False)
    err = get_last_db_error()
    return {
        "status": "OK" if not err else "DEGRADED",
        "framework": "FastAPI",
        "database": "postgresql" if get_postgres_url() else "sqlite",
        "db_connected": err is None,
        "db_error": err,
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
