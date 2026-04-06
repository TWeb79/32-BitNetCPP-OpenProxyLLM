"""
schemas.py – Pydantic models that exactly mirror the OpenAI REST API shapes.

References:
  https://platform.openai.com/docs/api-reference/chat/create
  https://platform.openai.com/docs/api-reference/completions/create
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, Field, field_validator


# ── shared primitives ─────────────────────────────────────────────────────────

class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant", "function", "tool"]
    content: Optional[str] = None
    name: Optional[str] = None


class Delta(BaseModel):
    role: Optional[str] = None
    content: Optional[str] = None


# ── /v1/chat/completions ──────────────────────────────────────────────────────

class ChatCompletionRequest(BaseModel):
    model: str = "llama-3-8b-1.58"
    messages: List[ChatMessage]
    max_tokens: Optional[int] = None
    temperature: Optional[float] = Field(default=0.7, ge=0.0, le=2.0)
    top_p: Optional[float] = Field(default=0.95, ge=0.0, le=1.0)
    n: Optional[int] = Field(default=1, ge=1, le=1)          # only 1 supported
    stream: Optional[bool] = False
    stop: Optional[Union[str, List[str]]] = None
    presence_penalty: Optional[float] = 0.0
    frequency_penalty: Optional[float] = 0.0
    user: Optional[str] = None
    # passthrough – ignored but accepted so clients don't 422
    logit_bias: Optional[Dict[str, Any]] = None
    logprobs: Optional[bool] = None
    top_logprobs: Optional[int] = None
    response_format: Optional[Dict[str, Any]] = None
    seed: Optional[int] = None
    tools: Optional[List[Any]] = None
    tool_choice: Optional[Any] = None

    @field_validator("n")
    @classmethod
    def only_one_choice(cls, v: int) -> int:  # noqa: N805
        if v != 1:
            raise ValueError("Only n=1 is supported by this server.")
        return v


class ChatChoice(BaseModel):
    index: int = 0
    message: ChatMessage
    finish_reason: Optional[str] = "stop"
    logprobs: Optional[Any] = None


class UsageStats(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class ChatCompletionResponse(BaseModel):
    id: str = Field(default_factory=lambda: f"chatcmpl-{uuid.uuid4().hex}")
    object: str = "chat.completion"
    created: int = Field(default_factory=lambda: int(time.time()))
    model: str
    choices: List[ChatChoice]
    usage: UsageStats = Field(default_factory=UsageStats)
    system_fingerprint: Optional[str] = None


# ── streaming chunks ──────────────────────────────────────────────────────────

class ChunkChoice(BaseModel):
    index: int = 0
    delta: Delta
    finish_reason: Optional[str] = None
    logprobs: Optional[Any] = None


class ChatCompletionChunk(BaseModel):
    id: str = Field(default_factory=lambda: f"chatcmpl-{uuid.uuid4().hex}")
    object: str = "chat.completion.chunk"
    created: int = Field(default_factory=lambda: int(time.time()))
    model: str
    choices: List[ChunkChoice]
    system_fingerprint: Optional[str] = None


# ── /v1/completions ───────────────────────────────────────────────────────────

class CompletionRequest(BaseModel):
    model: str = "llama-3-8b-1.58"
    prompt: Union[str, List[str]]
    max_tokens: Optional[int] = None
    temperature: Optional[float] = Field(default=0.7, ge=0.0, le=2.0)
    top_p: Optional[float] = Field(default=0.95, ge=0.0, le=1.0)
    n: Optional[int] = Field(default=1, ge=1, le=1)
    stream: Optional[bool] = False
    stop: Optional[Union[str, List[str]]] = None
    presence_penalty: Optional[float] = 0.0
    frequency_penalty: Optional[float] = 0.0
    user: Optional[str] = None
    echo: Optional[bool] = False
    best_of: Optional[int] = 1
    logit_bias: Optional[Dict[str, Any]] = None
    logprobs: Optional[int] = None
    suffix: Optional[str] = None


class CompletionChoice(BaseModel):
    text: str
    index: int = 0
    logprobs: Optional[Any] = None
    finish_reason: Optional[str] = "stop"


class CompletionResponse(BaseModel):
    id: str = Field(default_factory=lambda: f"cmpl-{uuid.uuid4().hex}")
    object: str = "text_completion"
    created: int = Field(default_factory=lambda: int(time.time()))
    model: str
    choices: List[CompletionChoice]
    usage: UsageStats = Field(default_factory=UsageStats)


# ── /v1/models ────────────────────────────────────────────────────────────────

class ModelCard(BaseModel):
    id: str
    object: str = "model"
    created: int = Field(default_factory=lambda: int(time.time()))
    owned_by: str = "local"
    permission: List[Any] = Field(default_factory=list)
    root: Optional[str] = None
    parent: Optional[str] = None


class ModelList(BaseModel):
    object: str = "list"
    data: List[ModelCard]


# ── error envelope ────────────────────────────────────────────────────────────

class ErrorDetail(BaseModel):
    message: str
    type: str = "server_error"
    param: Optional[str] = None
    code: Optional[str] = None


class ErrorResponse(BaseModel):
    error: ErrorDetail
