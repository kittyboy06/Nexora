import httpx
from httpx import ASGITransport
import pytest
from backend.app.main import create_app


@pytest.mark.asyncio
async def test_health_check_returns_ok():
    app = create_app()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/api/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert data["app_name"] == "NEXORA"
        assert "version" in data
        assert "timestamp" in data


@pytest.mark.asyncio
async def test_health_check_independent_of_installed_models(app_with_mock_models):
    app, _ = app_with_mock_models(installed=[])
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/api/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"
