import logging
from datetime import UTC, datetime
from typing import Any

import redis.asyncio as aioredis
from fastapi import APIRouter, status
from fastapi.responses import JSONResponse
from sqlalchemy import text

from api.config import get_settings
from shared.database import get_async_engine

router = APIRouter(tags=["Health"])
logger = logging.getLogger(__name__)


@router.get("/health", response_class=JSONResponse)
async def health_check() -> JSONResponse:
    settings = get_settings()
    db_status = "unknown"
    redis_status = "unknown"
    is_healthy = True

    # 1. Database check
    try:
        engine = get_async_engine()
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1;"))
            db_status = "connected"
    except Exception as exc:
        logger.error(f"Database health check failed: {exc}", exc_info=True)
        db_status = f"error: {str(exc)}"
        is_healthy = False

    # 2. Redis check
    try:
        r = aioredis.from_url(settings.REDIS_URL, socket_timeout=2.0)
        await r.ping()
        await r.aclose()
        redis_status = "connected"
    except Exception as exc:
        logger.error(f"Redis health check failed: {exc}", exc_info=True)
        redis_status = f"error: {str(exc)}"
        is_healthy = False

    overall_status = "ok" if is_healthy else "degraded"
    http_code = (
        status.HTTP_200_OK if is_healthy else status.HTTP_503_SERVICE_UNAVAILABLE
    )

    payload: dict[str, Any] = {
        "status": overall_status,
        "service": settings.SERVICE_NAME,
        "environment": settings.ENVIRONMENT,
        "timestamp": datetime.now(UTC).isoformat(),
        "dependencies": {
            "database": db_status,
            "redis": redis_status,
        },
    }

    return JSONResponse(status_code=http_code, content=payload)
