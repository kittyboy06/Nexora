from fastapi import APIRouter, Depends
from backend.app.api.dependencies import get_inference_guard, get_local_model_service
from backend.app.core.guard import InferenceGuard
from backend.app.models.chat import ChatRequest, ChatResponse
from backend.app.services.local_model_service import LocalModelService

router = APIRouter(prefix="/chat", tags=["Chat"])


@router.post("", response_model=ChatResponse, summary="Execute chat generation")
async def chat(
    request: ChatRequest,
    service: LocalModelService = Depends(get_local_model_service),
    guard: InferenceGuard = Depends(get_inference_guard),
) -> ChatResponse:
    """
    Generate model completion for client-provided message history.
    Enforces single-inference concurrency bounds to protect local memory and GPU VRAM.
    """
    async with guard.acquire():
        return await service.generate_chat(request)
