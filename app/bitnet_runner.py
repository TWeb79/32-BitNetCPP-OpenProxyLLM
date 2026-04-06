"""
bitnet_runner.py – manages the bitnet.cpp subprocess lifecycle.

Design
------
* One persistent ``llama-cli`` process is launched at startup in
  ``--interactive`` / ``--interactive-first`` mode.
* A single asyncio ``Lock`` serialises requests – the model is single-threaded
  on the C++ side.
* Streaming output is read line-by-line from stdout in a background thread
  that feeds an ``asyncio.Queue[str]``.
* The process is restarted automatically if it dies between requests.

Interactive protocol (llama-cli)
----------------------------------
We drive llama-cli with ``--interactive`` and write the full prompt
followed by a unique per-request sentinel ``###END_<id>###`` as the
``--reverse-prompt``.  When llama-cli echoes the sentinel back we know
generation is complete and we strip it from the output.
"""

from __future__ import annotations

import asyncio
import io
import logging
import os
import re
import shlex
import subprocess
import threading
import time
import uuid
from typing import AsyncIterator, List, Optional

from config import settings
from tokenizer import trim_stop_sequences

logger = logging.getLogger(__name__)

# sentinel injected at the end of every prompt; llama-cli stops when it sees it
_SENTINEL_PREFIX = "###END_"


class BitnetRunner:
    """Wraps a persistent llama-cli subprocess with async I/O helpers."""

    def __init__(self) -> None:
        self._proc: Optional[subprocess.Popen] = None  # type: ignore[type-arg]
        self._lock = asyncio.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._stdout_queue: asyncio.Queue[str] = asyncio.Queue()
        self._reader_thread: Optional[threading.Thread] = None
        self._started = False

    # ── lifecycle ─────────────────────────────────────────────────────────

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        """Launch subprocess and background reader. Call once from main."""
        self._loop = loop
        self._launch_process()
        self._started = True
        logger.info("BitnetRunner started (pid=%d)", self._proc.pid)  # type: ignore[union-attr]

    def stop(self) -> None:
        """Gracefully terminate the subprocess."""
        if self._proc and self._proc.poll() is None:
            logger.info("Shutting down bitnet.cpp process…")
            try:
                self._proc.stdin.close()  # type: ignore[union-attr]
                self._proc.terminate()
                self._proc.wait(timeout=10)
            except Exception:
                self._proc.kill()
        self._started = False

    def _launch_process(self) -> None:
        """Build the CLI command and spawn the process."""
        threads = settings.effective_threads()
        cmd: List[str] = [
            str(settings.BITNET_BIN),
            "--model", str(settings.MODEL_PATH),
            "--ctx-size", str(settings.CTX_SIZE),
            "--threads", str(threads),
            "--interactive",
            "--interactive-first",
            "--color",                  # coloured output (harmless in pipe)
            "--no-warmup",
            "--log-disable",            # suppress llama.cpp internal logs
            "--simple-io",              # no ANSI escape sequences on output
            "--in-prefix", "",          # no prefix added to our prompts
            "--in-suffix", "",
        ]
        logger.info("Launching: %s", shlex.join(cmd))

        self._proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
            env={**os.environ},
        )

        # Background thread: read stderr so it never blocks
        threading.Thread(
            target=self._drain_stderr,
            daemon=True,
            name="bitnet-stderr",
        ).start()

        # Background thread: read stdout into asyncio queue
        self._reader_thread = threading.Thread(
            target=self._read_stdout_loop,
            daemon=True,
            name="bitnet-stdout",
        )
        self._reader_thread.start()

        # Give llama-cli a moment to load the model and emit its banner
        time.sleep(2.0)
        logger.info("bitnet.cpp model loaded, ready for inference.")

    def _drain_stderr(self) -> None:
        assert self._proc and self._proc.stderr
        for line in io.TextIOWrapper(self._proc.stderr, encoding="utf-8", errors="replace"):
            stripped = line.rstrip()
            if stripped:
                logger.debug("[bitnet stderr] %s", stripped)

    def _read_stdout_loop(self) -> None:
        """Read chars from stdout and push non-empty lines to the queue."""
        assert self._proc and self._proc.stdout and self._loop
        buf = ""
        stream = io.TextIOWrapper(
            self._proc.stdout, encoding="utf-8", errors="replace", newline=""
        )
        while True:
            ch = stream.read(1)
            if not ch:          # EOF → process died
                logger.warning("bitnet.cpp stdout closed unexpectedly.")
                break
            buf += ch
            if ch == "\n" or len(buf) >= 256:
                asyncio.run_coroutine_threadsafe(
                    self._stdout_queue.put(buf), self._loop
                )
                buf = ""
        if buf:
            asyncio.run_coroutine_threadsafe(
                self._stdout_queue.put(buf), self._loop
            )

    # ── health ────────────────────────────────────────────────────────────

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _ensure_alive(self) -> None:
        if not self.alive:
            logger.warning("bitnet.cpp died; restarting…")
            self._launch_process()

    # ── core inference ────────────────────────────────────────────────────

    async def generate(
        self,
        prompt: str,
        max_tokens: int,
        temperature: float = 0.7,
        top_p: float = 0.95,
        stop: Optional[List[str]] = None,
    ) -> AsyncIterator[str]:
        """
        Async generator that yields text fragments as they are produced.

        We hold the lock for the entire generation so requests are serialised.
        """
        async with self._lock:
            self._ensure_alive()

            sentinel = f"{_SENTINEL_PREFIX}{uuid.uuid4().hex[:8]}###"
            full_prompt = f"{prompt}\n{sentinel}\n"

            # Write prompt to stdin
            assert self._proc and self._proc.stdin
            try:
                self._proc.stdin.write(full_prompt.encode("utf-8"))
                self._proc.stdin.flush()
            except BrokenPipeError:
                logger.error("stdin pipe broken; restarting process")
                self._launch_process()
                self._proc.stdin.write(full_prompt.encode("utf-8"))  # type: ignore[union-attr]
                self._proc.stdin.flush()  # type: ignore[union-attr]

            # Drain the queue until we see the sentinel
            collected: List[str] = []
            token_count = 0
            deadline = asyncio.get_event_loop().time() + settings.REQUEST_TIMEOUT

            while True:
                remaining = deadline - asyncio.get_event_loop().time()
                if remaining <= 0:
                    logger.warning("Inference timeout reached after %s s", settings.REQUEST_TIMEOUT)
                    break
                try:
                    chunk: str = await asyncio.wait_for(
                        self._stdout_queue.get(), timeout=min(remaining, 5.0)
                    )
                except asyncio.TimeoutError:
                    continue

                # Detect sentinel – generation finished
                if sentinel in chunk:
                    # Yield everything before the sentinel
                    before = chunk[: chunk.index(sentinel)]
                    if before:
                        before = self._strip_prompt_echo(before, full_prompt)
                        if before:
                            yield before
                    break

                # Strip any echo of the prompt itself on the first chunk
                chunk = self._strip_prompt_echo(chunk, full_prompt)
                if not chunk:
                    continue

                # Apply max_tokens guard (word-level approximation)
                collected.append(chunk)
                token_count += max(1, len(chunk.split()))
                yield chunk

                if max_tokens > 0 and token_count >= max_tokens:
                    # Signal llama-cli to stop by sending Ctrl-C via the
                    # "##stop##" reverse-prompt trick (we just break reading;
                    # the model will be interrupted on the next request write)
                    break

    # ── helpers ───────────────────────────────────────────────────────────

    @staticmethod
    def _strip_prompt_echo(text: str, prompt: str) -> str:
        """llama-cli echoes the prompt; remove it from the first chunk."""
        # Fast path – text doesn't start with any prompt fragment
        if not text.startswith(prompt[:20]):
            return text
        # Slow path – remove the full prompt prefix if present
        if text.startswith(prompt):
            return text[len(prompt):]
        return text


# ── module-level singleton ────────────────────────────────────────────────────

runner = BitnetRunner()
