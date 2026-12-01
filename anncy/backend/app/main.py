"""ASGI application entry point for the ANNCY FLOWERS API."""
from __future__ import annotations

import logging
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .config import settings
from .middleware import RequestLimits
from .routers import auth, catalog, operations, pos, products, reporting, statements, uploads

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    logger.info("ANNCY FLOWERS API starting")
    yield
    logger.info("ANNCY FLOWERS API stopped")


app = FastAPI(
    title="ANNCY FLOWERS POS & Business Management API",
    version="0.1.0",
    description="Authenticated API for ANNCY FLOWERS operations. All business writes are server-authoritative.",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-ID"],
)
app.add_middleware(RequestLimits)

for module in (auth, pos, catalog, products, operations, reporting, statements, uploads):
    app.include_router(module.router)


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = uuid.uuid4().hex
    request.state.request_id = request_id
    try:
        response = await call_next(request)
    except Exception:
        logger.exception("Unhandled API error request_id=%s path=%s", request_id, request.url.path)
        response = JSONResponse(status_code=500, content={"detail": "Internal server error", "request_id": request_id})
    response.headers["X-Request-ID"] = request_id
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.get("/health", tags=["system"])
def health():
    """Liveness endpoint; does not reveal infrastructure configuration."""
    return {"status": "ok"}
