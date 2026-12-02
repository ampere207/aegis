import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse

from .api import auth, repos
from .api.store_token import router as store_token_router
from .api.ws import router as ws_router
from .core.config import settings
from .services.lifecycle import shutdown_services, startup_services
from .services.neo4j_service import Neo4jService
from .services.qdrant_service import QdrantService
from .services.redis_client import redis_client
from .utils.logger import setup_logging
from .worker import start_embedded_worker, stop_embedded_worker

setup_logging()
logger = logging.getLogger(__name__)

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
CSRF_HEADER = "x-requested-with"


@asynccontextmanager
async def lifespan(app: FastAPI):
    await startup_services()
    if settings.EMBEDDED_WORKER:
        start_embedded_worker()
    logger.info("Aegis API ready")
    try:
        yield
    finally:
        await stop_embedded_worker()
        await shutdown_services()


app = FastAPI(title="Aegis API", version="0.2.0", lifespan=lifespan)


@app.middleware("http")
async def security_middleware(request: Request, call_next):
    # CSRF defence in depth (on top of SameSite=Lax cookies): state-changing API calls must carry a
    # custom header, which cross-site forms cannot set and cross-origin fetch cannot send without a
    # CORS preflight that only the frontend origin passes.
    if request.method in UNSAFE_METHODS and request.url.path.startswith("/api/"):
        origin = request.headers.get("origin")
        if origin and origin.rstrip("/") not in settings.allowed_origins:
            return JSONResponse({"detail": "Cross-origin request rejected"}, status_code=403)
        if request.headers.get(CSRF_HEADER, "").lower() != "aegis":
            return JSONResponse({"detail": "Missing X-Requested-With header"}, status_code=403)
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    if settings.is_production:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.FRONTEND_ORIGIN.rstrip("/")],
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-Requested-With"],
)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)

app.include_router(auth.router, prefix="/api/auth", tags=["auth"])
app.include_router(repos.router, prefix="/api/repos", tags=["repos"])
app.include_router(ws_router, prefix="/api", tags=["ws"])
app.include_router(store_token_router, prefix="/api", tags=["auth"])


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "services": {
            "neo4j": Neo4jService.available(),
            "qdrant": QdrantService.available(),
            "redis": redis_client.available,
            "ai_reasoning": bool(settings.GEMINI_API_KEY),
            "embedded_worker": settings.EMBEDDED_WORKER,
        },
    }
