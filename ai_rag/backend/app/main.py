"""FastAPI application factory.

Route order matters: the ``/api`` routers are registered first, then the built Angular
bundle is mounted at ``/`` with an ``index.html`` catch-all so Angular's client-side routes
deep-link correctly.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import APIRouter, FastAPI
from fastapi.responses import FileResponse, JSONResponse

from . import db
from .config import settings
from .routers import (
    admin,
    auth,
    chat,
    curated,
    departments,
    documents,
    exports,
    feedback,
    search,
    web_sources,
)
from .schemas import HealthResponse

log = logging.getLogger("rag.api")

API_ROUTERS = (
    auth.router,
    departments.router,
    documents.router,
    search.router,
    chat.router,
    exports.router,
    feedback.router,
    curated.router,
    web_sources.router,
    admin.router,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await db.create_pool()
    log.info("database pool ready")
    try:
        yield
    finally:
        await db.close_pool()


health_router = APIRouter(tags=["health"])


@health_router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    db_state = "ok"
    try:
        await db.fetchval("SELECT 1")
    except Exception as exc:  # noqa: BLE001 - health must never raise
        db_state = f"error: {exc}"

    async def probe(base: str) -> str:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                r = await client.get(f"{base.rstrip('/')}/v1/models")
                return "ok" if r.status_code == 200 else f"http {r.status_code}"
        except Exception as exc:  # noqa: BLE001
            return f"error: {type(exc).__name__}"

    return HealthResponse(
        db=db_state,
        embed=await probe(settings.embed_base_url),
        llm=await probe(settings.chat_base_url),
    )


def create_app() -> FastAPI:
    app = FastAPI(
        title="PTPTN RAG Knowledge Base",
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )

    api = APIRouter(prefix="/api")
    api.include_router(health_router)
    for router in API_ROUTERS:
        api.include_router(router)
    app.include_router(api)

    dist = settings.frontend_dist
    index = dist / "index.html"
    root = dist.resolve() if dist.is_dir() else None

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str):  # noqa: ANN202
        if path.startswith("api/"):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        if root is None:
            return JSONResponse({"detail": f"Frontend bundle not found at {dist}"}, 404)
        candidate = (root / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(root):
            return FileResponse(candidate)
        if index.is_file():
            return FileResponse(index)
        return JSONResponse({"detail": "Frontend bundle is not built"}, status_code=404)

    return app


app = create_app()
