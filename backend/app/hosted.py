"""Read-only public demo served alongside the built web app."""

from fastapi import Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app import config
from app.main import app

if not config.HOSTED_DEMO:
    raise RuntimeError("The hosted entry point requires explicit demo mode")


@app.middleware("http")
async def read_only(request: Request, call_next):
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        return JSONResponse(status_code=403, content={"error": {"message": "The hosted demo is read-only."}})
    return await call_next(request)


app.mount("/", StaticFiles(directory=config.PROJECT_DIR / "frontend" / "dist", html=True), name="dashboard")
