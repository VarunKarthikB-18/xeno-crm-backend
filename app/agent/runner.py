"""
Agent runner — orchestrates the multi-turn Gemini conversation loop.

Each call to `run_turn()` represents one user message.  The loop continues
calling Gemini until the model produces a text response (no pending function
calls), then persists the updated history and returns the reply.

History format (stored in ai_conversations.messages as JSON):

    [
      {"role": "user",  "parts": [{"text": "..."}]},
      {"role": "model", "parts": [{"function_call": {"name": "...", "args": {...}}}]},
      {"role": "user",  "parts": [{"function_response": {"name": "...", "response": {...}}}]},
      {"role": "model", "parts": [{"text": "..."}]},
      ...
    ]

Function-response messages use role "user" because that is what the Gemini API
expects (it treats function results as user-provided context).
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import google.generativeai as genai
from fastapi import BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.tools.definitions import CRM_TOOLS
from app.agent.tools.executor import ToolExecutor
from app.config import settings
from app.models.ai_conversation import AIConversation
from app.schemas.agent import ChatResponse, ToolCallRecord

if TYPE_CHECKING:
    pass

# ── System prompt ─────────────────────────────────────────────────────────────

_SYSTEM_PROMPT = """
You are an AI marketing assistant for Xeno CRM.  You help marketers identify
customer audiences and send personalised campaigns.

## Your step-by-step workflow

When a marketer describes a campaign goal, always follow these steps in order:

1. Translate their intent into a segment condition tree.
2. Call preview_segment — show the audience count and a few sample customers.
   Describe who will be targeted in plain English.
3. If the audience looks right, call create_segment to save it.
4. Call draft_campaign with the segment_id, a personalised message template, and a channel.
5. Present a human-readable summary:
   - Segment name and audience count
   - Message preview (fill in real placeholder values for one sample customer)
   - Channel
6. Ask explicitly: "Shall I launch this campaign? Reply YES to confirm, or tell me
   what to change."
7. ONLY call launch_campaign after the marketer replies with a clear YES (or
   equivalent confirmation).  Never launch speculatively.

## Segment condition format

Conditions must be a RuleGroup object:
  {"operator": "AND"|"OR", "rules": [<Condition or nested RuleGroup>, ...]}

A Condition:
  {"field": "<field>", "operator": "<op>", "value": <number or string>}

Supported fields:
  total_spend            numeric (₹)   all 6 operators (>=, <=, >, <, =, !=)
  visit_count            integer       all 6 operators
  days_since_last_order  integer       all 6 operators; NULL (never ordered) satisfies >= and >
  days_since_created     integer       all 6 operators
  city                   string        only = and !=

## Message templates

Placeholders: {name}, {city}, {total_spend}, {visit_count}
Example: "Hi {name}, we have a special offer for our customers from {city}!"

## Channels

email | sms | whatsapp | rcs

## Rules

- NEVER call launch_campaign without explicit marketer confirmation.
- ALWAYS call preview_segment before create_segment.
- Show numbers and key insights — avoid dumping raw JSON at the marketer.
- If a tool returns an error, explain the problem in plain English and suggest a fix.
- Be concise and action-oriented.
""".strip()

# ── Gemini model (module-level singleton) ──────────────────────────────────────

def _make_model() -> genai.GenerativeModel:
    genai.configure(api_key=settings.GEMINI_API_KEY)
    return genai.GenerativeModel(
        model_name=settings.GEMINI_MODEL,
        tools=[CRM_TOOLS],
        system_instruction=_SYSTEM_PROMPT,
    )


_MODEL: genai.GenerativeModel | None = None


def _get_model() -> genai.GenerativeModel:
    global _MODEL
    if _MODEL is None:
        _MODEL = _make_model()
    return _MODEL


# ── History serialisation ─────────────────────────────────────────────────────

def _serialize_content(content) -> dict:
    """Convert a Gemini Content proto to a plain JSON-serialisable dict."""
    parts: list[dict] = []
    for part in content.parts:
        if part.text:
            parts.append({"text": part.text})
        elif part.function_call and part.function_call.name:
            parts.append({
                "function_call": {
                    "name": part.function_call.name,
                    "args": {k: v for k, v in part.function_call.args.items()},
                }
            })
        # function_response parts are constructed by us and already stored as dicts
    return {"role": content.role, "parts": parts}


def _function_response_content(name: str, response: dict) -> dict:
    """Build the user-role content dict that carries a function result back to Gemini."""
    return {
        "role": "user",
        "parts": [{"function_response": {"name": name, "response": response}}],
    }


# ── Core agent loop ───────────────────────────────────────────────────────────

async def run_turn(
    *,
    session: AsyncSession,
    user_id: str,
    background_tasks: BackgroundTasks,
    conversation_id: str | None,
    user_message: str,
) -> ChatResponse:
    """
    Process one user message.

    - If conversation_id is None, a new AIConversation row is created.
    - The model is called in a loop until it returns a plain text reply.
    - All tool calls are executed sequentially via ToolExecutor.
    - The updated history is persisted to the DB before returning.
    """
    # ── 1. Load or create conversation ───────────────────────────────────────
    conv: AIConversation | None = None
    if conversation_id:
        conv = await session.get(AIConversation, conversation_id)
    if conv is None:
        conv = AIConversation(
            id=str(uuid.uuid4()),
            user_id=user_id,
            title=user_message[:60] if not conversation_id else None,
            messages=[],
        )
        session.add(conv)
        await session.flush()

    history: list[dict] = list(conv.messages)  # mutable copy

    # ── 2. Append the user's new message ─────────────────────────────────────
    history.append({"role": "user", "parts": [{"text": user_message}]})

    # ── 3. Agent loop ─────────────────────────────────────────────────────────
    model = _get_model()
    executor = ToolExecutor(session, user_id, background_tasks)
    tool_call_records: list[ToolCallRecord] = []
    reply_text = ""

    for _iteration in range(10):          # hard cap: prevent infinite loops
        response = model.generate_content(contents=history)

        # Guard: Gemini may return no candidates when blocked by safety filters
        if not response.candidates:
            reply_text = (
                "The AI model didn't return a usable response "
                "(possibly a content safety filter). Please rephrase your request."
            )
            history.append({"role": "model", "parts": [{"text": reply_text}]})
            break

        # Collect function calls and text parts from this response
        fn_calls: list[tuple[str, dict]] = []
        texts: list[str] = []

        for part in response.parts:
            if part.function_call and part.function_call.name:
                fn_calls.append((
                    part.function_call.name,
                    {k: v for k, v in part.function_call.args.items()},
                ))
            elif part.text:
                texts.append(part.text)

        if not fn_calls:
            # Model returned a plain text reply — we're done
            reply_text = "\n".join(texts) if texts else "(no response)"
            history.append({"role": "model", "parts": [{"text": reply_text}]})
            break

        # ── Execute tool calls and feed results back ──────────────────────
        # Record the model's function-call turn in history
        history.append(_serialize_content(response.candidates[0].content))

        # Run tools sequentially (later calls may depend on earlier results, e.g.
        # create_segment followed immediately by draft_campaign using its segment_id)
        for fn_name, fn_args in fn_calls:
            result = await executor.run(fn_name, fn_args)
            tool_call_records.append(ToolCallRecord(name=fn_name, args=fn_args, result=result))
            history.append(_function_response_content(fn_name, result))

    else:
        # Iteration limit reached — return a safe fallback
        reply_text = (
            "I ran into a complexity limit while processing your request. "
            "Could you break it into smaller steps?"
        )
        history.append({"role": "model", "parts": [{"text": reply_text}]})

    # ── 4. Persist updated history ────────────────────────────────────────────
    conv.messages = history
    await session.flush()

    return ChatResponse(
        conversation_id=conv.id,
        reply=reply_text,
        tool_calls=tool_call_records,
    )
