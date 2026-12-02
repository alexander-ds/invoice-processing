from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.v1.endpoints.sign_invoice import router as sign_router
from app.core.config import settings
from app.core.logging import configure_logging
from app.db.session import close_db, init_db
from app.infra.redis import create_redis_client


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    await init_db()
    app.state.redis = create_redis_client()
    try:
        yield
    finally:
        await app.state.redis.aclose()
        await close_db()


app = FastAPI(title=settings.app_name, lifespan=lifespan)
app.include_router(sign_router, prefix="/api/v1")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
