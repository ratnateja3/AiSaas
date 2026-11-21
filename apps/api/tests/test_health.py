from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from api.main import app


@pytest.mark.asyncio
async def test_health_check_endpoint():
    @asynccontextmanager
    async def mock_conn():
        mock_c = AsyncMock()
        mock_c.execute = AsyncMock()
        yield mock_c

    mock_engine = MagicMock()
    mock_engine.connect = mock_conn

    mock_redis = AsyncMock()
    mock_redis.ping = AsyncMock(return_value=True)
    mock_redis.aclose = AsyncMock()

    with patch("api.routes.health.get_async_engine", return_value=mock_engine):
        with patch("api.routes.health.aioredis.from_url", return_value=mock_redis):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://testserver") as client:
                response = await client.get("/health")
                assert response.status_code == 200

                data = response.json()
                assert data["status"] == "ok"
                assert data["service"] == "api"
                assert data["environment"] == "development"
                assert "timestamp" in data
                assert data["dependencies"]["database"] == "connected"
                assert data["dependencies"]["redis"] == "connected"
