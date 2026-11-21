import os
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Optional

from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import Session, sessionmaker

_async_engine: Optional[AsyncEngine] = None
_sync_engine = None
_async_session_factory = None
_sync_session_factory = None


def get_database_url() -> str:
    url = os.getenv(
        "DATABASE_URL",
        "postgresql+asyncpg://postgres:postgres@localhost:5432/sarvam_calling",
    )
    return url


def get_database_sync_url() -> str:
    url = os.getenv(
        "DATABASE_SYNC_URL",
        "postgresql+psycopg2://postgres:postgres@localhost:5432/sarvam_calling",
    )
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg2://")
    return url


def get_async_engine() -> AsyncEngine:
    global _async_engine
    if _async_engine is None:
        _async_engine = create_async_engine(
            get_database_url(),
            echo=os.getenv("DEBUG", "false").lower() == "true",
            future=True,
            pool_pre_ping=True,
        )
    return _async_engine


def get_sync_engine():
    global _sync_engine
    if _sync_engine is None:
        _sync_engine = create_engine(
            get_database_sync_url(),
            echo=os.getenv("DEBUG", "false").lower() == "true",
            future=True,
            pool_pre_ping=True,
        )
    return _sync_engine


def get_async_session_factory() -> async_sessionmaker[AsyncSession]:
    global _async_session_factory
    if _async_session_factory is None:
        _async_session_factory = async_sessionmaker(
            bind=get_async_engine(),
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
            class_=AsyncSession,
        )
    return _async_session_factory


def get_sync_session_factory() -> sessionmaker[Session]:
    global _sync_session_factory
    if _sync_session_factory is None:
        _sync_session_factory = sessionmaker(
            bind=get_sync_engine(),
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
        )
    return _sync_session_factory


async def set_current_org_id(session: AsyncSession, org_id: uuid.UUID | str) -> None:
    """Sets PostgreSQL session variable for Row-Level Security isolation."""
    await session.execute(
        text("SELECT set_config('app.current_org_id', :org_id, false)"),
        {"org_id": str(org_id)},
    )


@asynccontextmanager
async def tenant_session(org_id: uuid.UUID | str) -> AsyncGenerator[AsyncSession, None]:
    """Provides an async session with RLS org_id pre-configured."""
    factory = get_async_session_factory()
    async with factory() as session:
        await set_current_org_id(session, org_id)
        try:
            yield session
        finally:
            await session.close()


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """Dependency for providing an async database session per request."""
    factory = get_async_session_factory()
    async with factory() as session:
        try:
            yield session
        finally:
            await session.close()
