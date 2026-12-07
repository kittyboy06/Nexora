"""REST API routes for persistent Chat-First conversations and work-item creation."""

import json
from fastapi import APIRouter, BackgroundTasks, Depends, status
from fastapi.responses import StreamingResponse

from backend.app.api.dependencies import get_conversation_service
from backend.app.models.conversation import (
    ConversationCreateRequest,
    ConversationListResponse,
    ConversationMessageRequest,
    ConversationMessageResponse,
    ConversationResponse,
    WorkItemActionRequest,
    WorkItemActionResponse,
)
from backend.app.services.conversation_service import ConversationService

router = APIRouter(prefix="/conversations", tags=["Conversations"])


@router.get("", response_model=ConversationListResponse, summary="List all active conversations")
async def list_conversations(
    service: ConversationService = Depends(get_conversation_service),
) -> ConversationListResponse:
    """Return all non-archived conversations sorted by updated_at descending."""
    convs = await service.list_conversations()
    return ConversationListResponse(conversations=convs, count=len(convs))


@router.post("", response_model=ConversationResponse, status_code=status.HTTP_201_CREATED, summary="Create new conversation")
async def create_conversation(
    payload: ConversationCreateRequest,
    service: ConversationService = Depends(get_conversation_service),
) -> ConversationResponse:
    """Create a new persistent conversation."""
    conv = await service.create_conversation(title=payload.title)
    return ConversationResponse(conversation=conv)


@router.get("/{conversation_id}", response_model=ConversationResponse, summary="Get conversation transcript and work items")
async def get_conversation(
    conversation_id: str,
    service: ConversationService = Depends(get_conversation_service),
) -> ConversationResponse:
    """Get full message transcript and associated work items for a conversation."""
    conv = await service.get_conversation(conversation_id)
    return ConversationResponse(conversation=conv)


@router.delete("/{conversation_id}", summary="Delete conversation")
async def delete_conversation(
    conversation_id: str,
    service: ConversationService = Depends(get_conversation_service),
) -> dict[str, str]:
    """Delete or archive a conversation."""
    success = await service.delete_conversation(conversation_id)
    return {"status": "ok" if success else "not_found"}


@router.post("/{conversation_id}/messages", response_model=ConversationMessageResponse, summary="Submit message to conversation")
async def post_message(
    conversation_id: str,
    payload: ConversationMessageRequest,
    background_tasks: BackgroundTasks,
    service: ConversationService = Depends(get_conversation_service),
) -> ConversationMessageResponse:
    """
    Process a user message turn within a conversation.
    Classifies intent and either returns a direct conversational response
    or creates and dispatches an operational work item.
    """
    assistant_msg, work_item = await service.process_user_turn(
        conversation_id=conversation_id,
        content=payload.content,
        mode=payload.mode,
        model_override=payload.model_override,
        background_tasks=background_tasks,
    )
    title = await service.get_conversation_title(conversation_id)
    return ConversationMessageResponse(
        message=assistant_msg,
        work_item=work_item,
        conversation_title=title,
    )


@router.post("/{conversation_id}/messages/stream", summary="Stream message response to conversation")
async def stream_message(
    conversation_id: str,
    payload: ConversationMessageRequest,
    background_tasks: BackgroundTasks,
    service: ConversationService = Depends(get_conversation_service),
) -> StreamingResponse:
    """Stream tokens via Server-Sent Events (SSE) for a conversation turn."""

    async def _event_generator():
        yield ": stream-open\n\n"
        try:
            async for evt in service.stream_user_turn(
                conversation_id=conversation_id,
                content=payload.content,
                mode=payload.mode,
                model_override=payload.model_override,
                background_tasks=background_tasks,
            ):
                yield f"data: {json.dumps(evt)}\n\n"
        except Exception as exc:
            yield f"data: {json.dumps({'type': 'error', 'error': str(exc)})}\n\n"

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/{conversation_id}/cancel", summary="Cancel active generation in conversation")
async def cancel_generation(
    conversation_id: str,
    service: ConversationService = Depends(get_conversation_service),
) -> dict[str, str]:
    """Cancel an in-flight streaming generation for the given conversation."""
    cancelled = await service.cancel_generation(conversation_id)
    return {"status": "cancelled" if cancelled else "idle"}


@router.post(
    "/{conversation_id}/work-items/{work_item_id}/confirm",
    response_model=WorkItemActionResponse,
    summary="Confirm or reject a draft work item and dispatch to target module",
)
async def confirm_work_item(
    conversation_id: str,
    work_item_id: str,
    payload: WorkItemActionRequest,
    background_tasks: BackgroundTasks,
    service: ConversationService = Depends(get_conversation_service),
) -> WorkItemActionResponse:
    """Confirm or reject a conversation work item and dispatch it live."""
    work_item, message = await service.confirm_work_item(
        conversation_id=conversation_id,
        work_item_id=work_item_id,
        approved=payload.approved,
        payload=payload.payload,
        background_tasks=background_tasks,
    )
    return WorkItemActionResponse(work_item=work_item, message=message)


@router.get("/{conversation_id}/export", summary="Export sanitized conversation transcript")
async def export_conversation(
    conversation_id: str,
    service: ConversationService = Depends(get_conversation_service),
) -> dict[str, str]:
    """Export a conversation transcript as secret-scrubbed Markdown."""
    from backend.app.core.security_scrubber import scrub_secrets

    conv = await service.get_conversation(conversation_id)
    lines = [f"# {scrub_secrets(conv.title)}", ""]
    for msg in conv.messages:
        lines.append(f"## {msg.role.upper()} ({msg.created_at.isoformat()})")
        lines.append(scrub_secrets(msg.content))
        lines.append("")
    return {
        "conversation_id": conv.conversation_id,
        "format": "markdown",
        "content": "\n".join(lines),
    }
