import asyncio
import httpx
from httpx import ASGITransport
import pytest

from backend.app.core.exceptions import InferenceTimeoutException
from backend.app.models.chat import ChatMessage, ChatResponse


@pytest.mark.asyncio
async def test_chat_success(app_with_mock_models):
    def handler(req):
        return ChatResponse(
            message=ChatMessage(role="assistant", content="Hello! I am NEXORA."),
            model="qwen3.5-9b-q4_k_m.gguf",
            done=True,
            eval_count=24,
            duration_ms=1500.0,
        )

    app, _ = app_with_mock_models(chat_handler=handler)
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        payload = {"messages": [{"role": "user", "content": "Hello NEXORA"}]}
        resp = await client.post("/api/chat", json=payload)
        assert resp.status_code == 200
        data = resp.json()
        assert data["message"]["role"] == "assistant"
        assert data["message"]["content"] == "Hello! I am NEXORA."
        assert data["model"] == "qwen3.5-9b-q4_k_m.gguf"
        assert data["done"] is True
        assert data["eval_count"] == 24
        assert data["duration_ms"] == 1500.0


@pytest.mark.asyncio
async def test_chat_validation_error_empty_messages(app_with_mock_models):
    app, _ = app_with_mock_models()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post("/api/chat", json={"messages": []})
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.asyncio
async def test_chat_no_models_installed_returns_404(app_with_mock_models):
    app, _ = app_with_mock_models(installed=[])
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post("/api/chat", json={"messages": [{"role": "user", "content": "Ping"}]})
        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "MODEL_NOT_INSTALLED"


@pytest.mark.asyncio
async def test_chat_model_not_found_returns_404(app_with_mock_models):
    app, _ = app_with_mock_models(installed=["different-model.gguf"])
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/chat",
            json={"model": "missing-model.gguf", "messages": [{"role": "user", "content": "Ping"}]},
        )
        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "MODEL_NOT_FOUND"


@pytest.mark.asyncio
async def test_chat_inference_timeout_returns_504(app_with_mock_models):
    def timeout_handler(_req):
        raise InferenceTimeoutException(timeout_seconds=2.0)

    app, _ = app_with_mock_models(chat_handler=timeout_handler)
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post("/api/chat", json={"messages": [{"role": "user", "content": "Long task"}]})
        assert resp.status_code == 504
        assert resp.json()["error"]["code"] == "INFERENCE_TIMEOUT"


@pytest.mark.asyncio
async def test_chat_concurrency_busy_returns_503(app_with_mock_models):
    async def slow_handler(_req):
        await asyncio.sleep(0.3)
        return ChatResponse(
            message=ChatMessage(role="assistant", content="Finished"),
            model="qwen3.5-9b-q4_k_m.gguf",
            done=True,
        )

    app, _ = app_with_mock_models(chat_handler=slow_handler)
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        payload = {"messages": [{"role": "user", "content": "Concurrent 1"}]}
        res1, res2 = await asyncio.gather(
            client.post("/api/chat", json=payload),
            client.post("/api/chat", json=payload),
        )
        statuses = [res1.status_code, res2.status_code]
        assert 200 in statuses
        assert 503 in statuses
        busy_res = res1 if res1.status_code == 503 else res2
        assert busy_res.json()["error"]["code"] == "INFERENCE_BUSY"
