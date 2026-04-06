"""
main.py – FastAPI application entry-point.

Routes
------
GET  /health                       liveness probe
GET  /v1/models                    list available models
POST /v1/chat/completions          chat (streaming + non-streaming)
POST /v1/completions               raw text completion
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from contextlib import asynccontextmanager
from typing import List, Optional, Union

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from bitnet_runner import runner
from config import settings
from schemas import (
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChatChoice,
    ChatMessage,
    CompletionRequest,
    CompletionResponse,
    CompletionChoice,
    ErrorDetail,
    ErrorResponse,
    ModelCard,
    ModelList,
    UsageStats,
)
from streaming import (
    chat_stream,
    collect_stream,
    completion_stream,
)
from tokenizer import (
    estimate_tokens,
    format_chat_prompt,
    format_completion_prompt,
    trim_stop_sequences,
)

# ── logging ───────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL, logging.INFO),
    format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%S",
)
logger = logging.getLogger("bitnet_server")


# ── lifespan ──────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):  # noqa: ANN001
    # ── startup ──
    logger.info("=" * 60)
    logger.info("BitNet OpenAI-compatible server starting")
    logger.info("  Model  : %s", settings.MODEL_PATH)
    logger.info("  Threads: %d", settings.effective_threads())
    logger.info("  Ctx    : %d tokens", settings.CTX_SIZE)
    logger.info("=" * 60)

    try:
        settings.validate()
    except FileNotFoundError as exc:
        logger.critical("Startup validation failed: %s", exc)
        raise SystemExit(1) from exc

    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, runner.start, loop)
    logger.info("Inference engine ready.")

    yield  # ── running ──

    # ── shutdown ──
    logger.info("Shutting down inference engine…")
    runner.stop()
    logger.info("Goodbye.")


# ── app ───────────────────────────────────────────────────────────────────────

app = FastAPI(
    title="BitNet OpenAI-compatible API",
    description="Local LLM server powered by bitnet.cpp",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── error handler ─────────────────────────────────────────────────────────────

@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled exception on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content=ErrorResponse(
            error=ErrorDetail(message=str(exc), type="server_error")
        ).model_dump(),
    )


# ── health ────────────────────────────────────────────────────────────────────

@app.get("/health", tags=["ops"])
async def health():
    return {
        "status": "ok" if runner.alive else "degraded",
        "model": settings.MODEL_ID,
        "uptime": time.time(),
    }

@app.get("/", include_in_schema=False)
async def root():
    return {"message": "BitNet OpenAI-compatible API. See /docs for API reference."}


# ── /v1/models ────────────────────────────────────────────────────────────────

@app.get("/v1/models", response_model=ModelList, tags=["models"])
async def list_models():
    return ModelList(
        data=[
            ModelCard(
                id=settings.MODEL_ID,
                owned_by="local",
                root=settings.MODEL_ID,
            )
        ]
    )


# ── /v1/chat/completions ──────────────────────────────────────────────────────

@app.post("/v1/chat/completions", tags=["inference"])
async def chat_completions(request: ChatCompletionRequest):
    if not runner.alive:
        raise HTTPException(status_code=503, detail="Inference engine unavailable")

    prompt = format_chat_prompt(request.messages)
    prompt_tokens = estimate_tokens(prompt)
    max_tokens = request.max_tokens or settings.MAX_TOKENS_DEFAULT

    # normalise stop sequences
    stop: Optional[List[str]] = None
    if request.stop:
        stop = [request.stop] if isinstance(request.stop, str) else list(request.stop)

    text_gen = runner.generate(
        prompt=prompt,
        max_tokens=max_tokens,
        temperature=request.temperature or 0.7,
        top_p=request.top_p or 0.95,
        stop=stop,
    )

    if request.stream:
        cid = f"chatcmpl-{uuid.uuid4().hex}"
        return StreamingResponse(
            chat_stream(text_gen, model=request.model, completion_id=cid),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    # ── non-streaming: collect then return ───────────────────────────────
    full_text = await collect_stream(text_gen)
    full_text = trim_stop_sequences(full_text, stop)
    completion_tokens = estimate_tokens(full_text)

    return ChatCompletionResponse(
        model=request.model,
        choices=[
            ChatChoice(
                index=0,
                message=ChatMessage(role="assistant", content=full_text),
                finish_reason="stop",
            )
        ],
        usage=UsageStats(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
        ),
    )


# ── /v1/completions ───────────────────────────────────────────────────────────

@app.post("/v1/completions", tags=["inference"])
async def completions(request: CompletionRequest):
    if not runner.alive:
        raise HTTPException(status_code=503, detail="Inference engine unavailable")

    raw_prompt = request.prompt if isinstance(request.prompt, str) else "\n".join(request.prompt)
    prompt = format_completion_prompt(raw_prompt)
    prompt_tokens = estimate_tokens(prompt)
    max_tokens = request.max_tokens or settings.MAX_TOKENS_DEFAULT

    stop: Optional[List[str]] = None
    if request.stop:
        stop = [request.stop] if isinstance(request.stop, str) else list(request.stop)

    text_gen = runner.generate(
        prompt=prompt,
        max_tokens=max_tokens,
        temperature=request.temperature or 0.7,
        top_p=request.top_p or 0.95,
        stop=stop,
    )

    if request.stream:
        cid = f"cmpl-{uuid.uuid4().hex}"
        return StreamingResponse(
            completion_stream(text_gen, model=request.model, completion_id=cid),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    full_text = await collect_stream(text_gen)
    full_text = trim_stop_sequences(full_text, stop)
    completion_tokens = estimate_tokens(full_text)

    return CompletionResponse(
        model=request.model,
        choices=[
            CompletionChoice(
                text=full_text,
                index=0,
                finish_reason="stop",
            )
        ],
        usage=UsageStats(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
        ),
    )


# ── entrypoint ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host=settings.HOST,
        port=settings.PORT,
        log_level=settings.LOG_LEVEL.lower(),
        access_log=True,
        loop="asyncio",
    )
