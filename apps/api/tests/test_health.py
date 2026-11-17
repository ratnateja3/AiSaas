import pytest
from httpx import ASGITransport, AsyncClient

from api.main import app


@pytest.mark.asyncio
async def test_health_check_endpoint():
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
