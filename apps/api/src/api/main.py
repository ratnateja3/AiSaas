import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.config import get_settings
from api.logging import setup_logging
from api.routes.health import router as health_router
from api.routes.telephony import router as telephony_router

settings = get_settings()
setup_logging(service_name=settings.SERVICE_NAME, log_level=settings.LOG_LEVEL)
logger = logging.getLogger("api.main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info(
        f"Starting {settings.SERVICE_NAME} in {settings.ENVIRONMENT} mode",
        extra={"environment": settings.ENVIRONMENT, "debug": settings.DEBUG},
    )
    yield
    logger.info(f"Shutting down {settings.SERVICE_NAME}")


def create_app() -> FastAPI:
    app = FastAPI(
        title="Sarvam AI Calling SaaS API",
        version="0.1.0",
        description="REST API for AI Voice Calling Agents in Indian Regional Languages",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health_router)
    app.include_router(telephony_router)
    return app


app = create_app()
