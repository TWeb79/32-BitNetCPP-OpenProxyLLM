"""
config.py – centralised configuration loaded from environment variables.
All tunables live here; nothing else imports os.environ directly.
"""

from __future__ import annotations

import os
from pathlib import Path


class Settings:
    # ── model ──────────────────────────────────────────────────────────────
    MODEL_PATH: Path = Path(os.getenv("MODEL_PATH", "/models/llama3-8b-1.58.gguf"))
    MODEL_ID: str = os.getenv("MODEL_ID", "llama-3-8b-1.58")

    # ── runtime ────────────────────────────────────────────────────────────
    # 0 → auto-detect (os.cpu_count())
    THREADS: int = int(os.getenv("THREADS", "0"))
    CTX_SIZE: int = int(os.getenv("CTX_SIZE", "4096"))
    MAX_TOKENS_DEFAULT: int = int(os.getenv("MAX_TOKENS_DEFAULT", "512"))

    # ── network ────────────────────────────────────────────────────────────
    HOST: str = os.getenv("HOST", "0.0.0.0")
    PORT: int = int(os.getenv("PORT", "8000"))

    # ── logging ────────────────────────────────────────────────────────────
    LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO").upper()

    # ── bitnet binary ──────────────────────────────────────────────────────
    BITNET_BIN: Path = Path(os.getenv("BITNET_BIN", "/app/bitnet.cpp/build/bin/llama-cli"))

    # ── queue / concurrency ────────────────────────────────────────────────
    REQUEST_TIMEOUT: float = float(os.getenv("REQUEST_TIMEOUT", "120.0"))
    MAX_QUEUE_SIZE: int = int(os.getenv("MAX_QUEUE_SIZE", "32"))

    def effective_threads(self) -> int:
        """Return configured threads, falling back to cpu_count."""
        if self.THREADS > 0:
            return self.THREADS
        detected = os.cpu_count() or 4
        return max(1, detected)

    def validate(self) -> None:
        """Raise on obviously wrong config at startup."""
        if not self.MODEL_PATH.exists():
            raise FileNotFoundError(
                f"Model file not found: {self.MODEL_PATH}\n"
                "Mount your .gguf model into /models and set MODEL_PATH."
            )
        if not self.BITNET_BIN.exists():
            raise FileNotFoundError(
                f"bitnet.cpp binary not found: {self.BITNET_BIN}\n"
                "Ensure the Docker build compiled bitnet.cpp successfully."
            )


settings = Settings()
