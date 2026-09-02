"""FastAPI application entrypoint for the Sentinel Trust Console."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes_evidence import router as evidence_router
from app.api.routes_metrics import router as metrics_router
from app.api.routes_score import router as score_router
from app.models.db import init_db

app = FastAPI(title="Sentinel Risk API", version="0.1.0", description="Defense-only fraud risk and evidence drafting.")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:5174", "http://127.0.0.1:5174"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(score_router)
app.include_router(metrics_router)
app.include_router(evidence_router)


@app.on_event("startup")
def startup() -> None:
    """Ensure local persistence is ready before serving requests."""

    init_db()


@app.get("/health", tags=["system"])
def health() -> dict[str, str | bool]:
    """Expose a minimal health check for the demo runner."""

    return {"status": "ok", "human_review_required": True}
