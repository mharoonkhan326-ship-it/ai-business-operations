"""FastAPI application entrypoint."""

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.discovery_routes import router as discovery_router
from app.api.routes import router
from app.config import get_settings
from app.core.errors import AppError

settings = get_settings()

app = FastAPI(
    title="AI Business Operations Manager",
    version="0.1.0",
    docs_url="/docs" if settings.app_env != "production" else None,
    redoc_url=None,
    openapi_url="/openapi.json" if settings.app_env != "production" else None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "X-CSRF-Token", "X-Business-Id"],
)
app.include_router(router, prefix="/api")
app.include_router(discovery_router, prefix="/api")


@app.on_event("startup")
def _ensure_language_columns() -> None:
    if not settings.database_admin_url:
        return
    from app.db import admin_engine
    from app.schema_setup import ensure_discovery_schema, ensure_inbox_schema, ensure_language_schema

    engine = admin_engine()
    try:
        ensure_language_schema(engine)
        ensure_discovery_schema(engine)
        ensure_inbox_schema(engine)
    finally:
        engine.dispose()


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.exception_handler(AppError)
async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message, "code": exc.code})
