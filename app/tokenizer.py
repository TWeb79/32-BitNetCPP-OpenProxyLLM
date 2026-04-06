"""
tokenizer.py – lightweight token-counting and prompt-formatting utilities.

We avoid loading a full tokenizer at runtime (no sentencepiece dependency in
the base image).  Instead we use a character-based heuristic that is accurate
enough for usage reporting, and we format prompts using the Llama-3 chat
template so bitnet.cpp receives a clean single-string prompt.
"""

from __future__ import annotations

import re
from typing import List

from schemas import ChatMessage


# ── character-to-token heuristic ──────────────────────────────────────────────
# GPT-family average is ~4 chars/token; Llama-3 is similar.
_CHARS_PER_TOKEN = 4.0


def estimate_tokens(text: str) -> int:
    """Fast heuristic token count – good enough for usage stats."""
    return max(1, round(len(text) / _CHARS_PER_TOKEN))


# ── Llama-3 instruct prompt template ─────────────────────────────────────────
# <|begin_of_text|>
# <|start_header_id|>system<|end_header_id|>\n\n{system}<|eot_id|>
# <|start_header_id|>user<|end_header_id|>\n\n{user}<|eot_id|>
# <|start_header_id|>assistant<|end_header_id|>\n\n

_BOS = "<|begin_of_text|>"
_EOT = "<|eot_id|>"
_HEADER_START = "<|start_header_id|>"
_HEADER_END = "<|end_header_id|>"


def format_chat_prompt(messages: List[ChatMessage]) -> str:
    """Convert a list of ChatMessage objects to a Llama-3 instruct prompt."""
    parts: List[str] = [_BOS]

    for msg in messages:
        role = msg.role
        content = (msg.content or "").strip()
        parts.append(
            f"{_HEADER_START}{role}{_HEADER_END}\n\n{content}{_EOT}\n"
        )

    # Open the assistant turn so the model continues from here
    parts.append(f"{_HEADER_START}assistant{_HEADER_END}\n\n")
    return "".join(parts)


def format_completion_prompt(prompt: str) -> str:
    """Pass raw completion prompts through unchanged."""
    return prompt


# ── stop-sequence helpers ─────────────────────────────────────────────────────

_LLAMA3_STOP_TOKENS = {
    "<|eot_id|>",
    "<|end_of_text|>",
    "<|start_header_id|>",
}


def trim_stop_sequences(text: str, extra_stops: List[str] | None = None) -> str:
    """Remove trailing stop tokens / sequences from generated text."""
    stops = list(_LLAMA3_STOP_TOKENS)
    if extra_stops:
        stops.extend(extra_stops if isinstance(extra_stops, list) else [extra_stops])

    for seq in stops:
        idx = text.find(seq)
        if idx != -1:
            text = text[:idx]
    return text.strip()


def split_into_words(text: str) -> List[str]:
    """
    Split text into word-level tokens for streaming simulation.
    Preserves whitespace so reassembly is lossless.
    """
    return re.split(r"(\s+)", text)
