import json

import pytest
from backend.app.core.config import Settings
from backend.app.core.guard import InferenceGuard
from backend.app.models.model_profile import TaskKind
from backend.app.services.model_registry import HybridModelRouter, ModelProfileRegistry


class FakeModelProvider:
    def __init__(self, answers):
        self.answers = list(answers)
        self.requests = []

    async def list_models(self):
        class Item:
            name = "router-small:latest"
        class Worker:
            name = "worker-large:latest"
        return [Item(), Worker()]

    @staticmethod
    def model_matches(target, available):
        return target in available or f"{target}:latest" in available

    async def generate_chat(self, request):
        self.requests.append(request)
        class Message:
            def __init__(self, content):
                self.content = content
        class Response:
            def __init__(self, content):
                self.message = Message(content)
        return Response(self.answers.pop(0))


@pytest.fixture
def profiles_file(tmp_path):
    path = tmp_path / "profiles.json"
    path.write_text(json.dumps({"profiles": [
        {"profile_id": "router", "model": "router-small", "specialties": ["general"], "role": "router"},
        {"profile_id": "general", "model": "worker-large", "specialties": ["general"]},
        {"profile_id": "coder", "model": "worker-large", "specialties": ["code"], "system_instruction": "Code carefully."},
        {"profile_id": "researcher", "model": "worker-large", "specialties": ["research"]},
    ]}), encoding="utf-8")
    return path


def make_router(profiles_file, model_provider, primary_model="worker-large"):
    settings = Settings(
        ACTIVE_MODEL=primary_model,
        MODEL_ROUTER_MODEL="router-small",
        MODEL_ROUTER_CONFIDENCE_THRESHOLD=0.65,
        MODEL_PROFILES_FILE=str(profiles_file),
    )
    return HybridModelRouter(ModelProfileRegistry(settings), settings, model_provider, InferenceGuard())


@pytest.mark.asyncio
async def test_routes_confident_classification_to_specialist(profiles_file):
    provider = FakeModelProvider(['{"task_kind":"code","confidence":0.94}'])
    decision = await make_router(profiles_file, provider).route("Implement a parser")
    assert decision.profile_id == "coder"
    assert decision.model == "worker-large"
    assert decision.task_kind == TaskKind.CODE
    assert len(provider.requests) == 1


@pytest.mark.asyncio
async def test_uncertain_small_router_escalates_to_primary_model(profiles_file):
    provider = FakeModelProvider([
        '{"task_kind":"general","confidence":0.4}',
        '{"task_kind":"research","confidence":0.9}',
    ])
    decision = await make_router(profiles_file, provider).route("Compare two published studies")
    assert decision.profile_id == "researcher"
    assert decision.escalated is True
    assert [request.model for request in provider.requests] == ["router-small", "worker-large"]


@pytest.mark.asyncio
async def test_manual_profile_override_skips_classifier(profiles_file):
    provider = FakeModelProvider([])
    decision = await make_router(profiles_file, provider).route("anything", profile_override="coder")
    assert decision.profile_id == "coder"
    assert decision.reason == "manual profile override"
    assert provider.requests == []


@pytest.mark.asyncio
async def test_invalid_classifier_falls_back_to_task_signals(profiles_file):
    provider = FakeModelProvider(["not json"])
    decision = await make_router(profiles_file, provider).route("Please debug this Python function")
    assert decision.profile_id == "coder"
    assert decision.task_kind == TaskKind.CODE
    assert "fallback" in decision.reason


@pytest.mark.asyncio
async def test_same_router_and_primary_model_uses_fallback_without_duplicate_call(profiles_file):
    provider = FakeModelProvider(['{"task_kind":"general","confidence":0.3}'])
    decision = await make_router(profiles_file, provider, primary_model="router-small").route("Debug this Python code")
    assert decision.profile_id == "coder"
    assert decision.escalated is False
    assert len(provider.requests) == 1


def test_profile_registry_reload_updates_catalogue(profiles_file):
    settings = Settings(
        ACTIVE_MODEL="worker-large",
        MODEL_ROUTER_MODEL="router-small",
        MODEL_PROFILES_FILE=str(profiles_file),
    )
    registry = ModelProfileRegistry(settings)
    assert len(registry.catalogue.profiles) == 4

    # Update file with an extra profile
    new_data = {
        "profiles": [
            {"profile_id": "router", "model": "router-small", "specialties": ["general"], "role": "router"},
            {"profile_id": "general", "model": "worker-large", "specialties": ["general"]},
            {"profile_id": "coder", "model": "worker-large", "specialties": ["code"]},
            {"profile_id": "researcher", "model": "worker-large", "specialties": ["research"]},
            {"profile_id": "analyst", "model": "worker-large", "specialties": ["reasoning"]},
        ]
    }
    profiles_file.write_text(json.dumps(new_data), encoding="utf-8")
    reloaded = registry.reload()
    assert len(reloaded.profiles) == 5
    assert registry.profile("analyst").profile_id == "analyst"

