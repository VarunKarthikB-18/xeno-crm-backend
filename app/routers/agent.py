from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import runner
from app.config import settings
from app.database import get_db
from app.lib.auth import get_current_user
from app.models.ai_conversation import AIConversation
from app.models.user import User
from app.schemas.agent import (
    ChatRequest,
    ChatResponse,
    ConversationOut,
)

router = APIRouter(prefix="/agent", tags=["agent"])


def _require_gemini() -> None:
    if not settings.GEMINI_API_KEY:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="GEMINI_API_KEY is not configured. Add it to your .env file.",
        )


# ── Start a new conversation ──────────────────────────────────────────────────

@router.post(
    "/conversations",
    response_model=ChatResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Start a new agent conversation",
)
async def start_conversation(
    body: ChatRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Send the first message to the agent.  A new conversation is created and
    its ID is returned in the response — use it for subsequent messages.
    """
    _require_gemini()
    return await runner.run_turn(
        session=db,
        user_id=current_user.id,
        background_tasks=background_tasks,
        conversation_id=None,
        user_message=body.message,
    )


# ── Continue an existing conversation ────────────────────────────────────────

@router.post(
    "/conversations/{conversation_id}/message",
    response_model=ChatResponse,
    summary="Send a message in an existing conversation",
)
async def send_message(
    conversation_id: str,
    body: ChatRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Continue a conversation.  The agent has full memory of all prior turns.
    Use this endpoint for follow-ups, confirmations ("YES, launch it"), or
    corrections ("change the channel to SMS").
    """
    _require_gemini()

    # Verify the conversation belongs to the authenticated user
    conv = await db.get(AIConversation, conversation_id)
    if not conv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    if conv.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    return await runner.run_turn(
        session=db,
        user_id=current_user.id,
        background_tasks=background_tasks,
        conversation_id=conversation_id,
        user_message=body.message,
    )


# ── List conversations ────────────────────────────────────────────────────────

@router.get(
    "/conversations",
    response_model=list[ConversationOut],
    summary="List all conversations for the current user",
)
async def list_conversations(
    skip: int = 0,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rows = await db.execute(
        select(AIConversation)
        .where(AIConversation.user_id == current_user.id)
        .order_by(AIConversation.updated_at.desc())
        .offset(skip)
        .limit(limit)
    )
    return [ConversationOut.model_validate(c) for c in rows.scalars()]


# ── Get a single conversation (with full message history) ─────────────────────

@router.get(
    "/conversations/{conversation_id}",
    summary="Get a conversation with its full message history",
)
async def get_conversation(
    conversation_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    conv = await db.get(AIConversation, conversation_id)
    if not conv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    if conv.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    # Return metadata + the full message list (filtered to user/model text turns only)
    readable_messages = [
        {"role": m["role"], "text": m["parts"][0].get("text", "")}
        for m in conv.messages
        if m["parts"] and "text" in m["parts"][0]
    ]

    return {
        "id":               conv.id,
        "title":            conv.title,
        "created_at":       conv.created_at,
        "updated_at":       conv.updated_at,
        "messages":         readable_messages,
        "total_turns":      len(readable_messages),
    }
