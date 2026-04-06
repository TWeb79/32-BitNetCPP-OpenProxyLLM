"""
streaming.py – Server-Sent Event (SSE) helpers for streaming inference.

Handles:
  * Encoding individual ChatCompletionChunk objects as ``data: {...}\\n\\n``
  * Emitting the terminal ``data: [DONE]\\n\\n`` frame
  * Wrapping an async generator of text fragments into an SSE stream
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from typing import AsyncIterator, List, Optional

from schemas import ChatCompletionChunk, ChunkChoice, CompletionResponse, CompletionChoice, Delta, UsageStats

logger = logging.getLogger(__name__)

_DONE_FRAME = "data: [DONE]\n\n"


def _chunk_to_sse(chunk: ChatCompletionChunk) -> str:
    return f"data: {chunk.model_dump_json()}\n\n"


async def chat_stream(
    text_stream: AsyncIterator[str],
    model: str,
    completion_id: Optional[str] = None,
) -> AsyncIterator[str]:
    """
    Wrap a raw text stream into OpenAI-compatible SSE chat chunks.

    Yields strings that are ready to write directly to the HTTP response.
    """
    cid = completion_id or f"chatcmpl-{uuid.uuid4().hex}"
    created = int(time.time())

    # ── first chunk: role announcement ───────────────────────────────────
    first = ChatCompletionChunk(
        id=cid,
        created=created,
        model=model,
        choices=[
            ChunkChoice(
                index=0,
                delta=Delta(role="assistant", content=""),
                finish_reason=None,
            )
        ],
    )
    yield _chunk_to_sse(first)

    # ── content chunks ───────────────────────────────────────────────────
    finish_reason: Optional[str] = None
    try:
        async for fragment in text_stream:
            if not fragment:
                continue
            chunk = ChatCompletionChunk(
                id=cid,
                created=created,
                model=model,
                choices=[
                    ChunkChoice(
                        index=0,
                        delta=Delta(content=fragment),
                        finish_reason=None,
                    )
                ],
            )
            yield _chunk_to_sse(chunk)
        finish_reason = "stop"
    except Exception as exc:
        logger.error("Streaming error: %s", exc)
        finish_reason = "error"

    # ── final chunk: finish_reason ────────────────────────────────────────
    final = ChatCompletionChunk(
        id=cid,
        created=created,
        model=model,
        choices=[
            ChunkChoice(
                index=0,
                delta=Delta(),
                finish_reason=finish_reason,
            )
        ],
    )
    yield _chunk_to_sse(final)
    yield _DONE_FRAME


async def completion_stream(
    text_stream: AsyncIterator[str],
    model: str,
    completion_id: Optional[str] = None,
) -> AsyncIterator[str]:
    """
    Wrap a raw text stream into OpenAI-compatible SSE completion chunks.
    """
    cid = completion_id or f"cmpl-{uuid.uuid4().hex}"
    created = int(time.time())

    try:
        async for fragment in text_stream:
            if not fragment:
                continue
            payload = {
                "id": cid,
                "object": "text_completion",
                "created": created,
                "model": model,
                "choices": [
                    {
                        "text": fragment,
                        "index": 0,
                        "logprobs": None,
                        "finish_reason": None,
                    }
                ],
            }
            yield f"data: {json.dumps(payload)}\n\n"
    except Exception as exc:
        logger.error("Completion streaming error: %s", exc)

    # terminal chunk
    terminal = {
        "id": cid,
        "object": "text_completion",
        "created": created,
        "model": model,
        "choices": [{"text": "", "index": 0, "logprobs": None, "finish_reason": "stop"}],
    }
    yield f"data: {json.dumps(terminal)}\n\n"
    yield _DONE_FRAME


async def collect_stream(stream: AsyncIterator[str]) -> str:
    """Consume an async text generator and return the full concatenated string."""
    parts: List[str] = []
    async for fragment in stream:
        parts.append(fragment)
    return "".join(parts)
