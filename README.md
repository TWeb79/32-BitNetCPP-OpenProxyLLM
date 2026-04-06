# BitNet OpenAI-compatible API Server

A production-ready local LLM server that exposes an **OpenAI-compatible REST API**
powered by [bitnet.cpp](https://github.com/microsoft/BitNet) and the
**Llama-3-8B-1.58** 1-bit quantised model running entirely on CPU.

Drop-in replacement for the OpenAI API — works with **LangChain, OpenWebUI,
LiteLLM, Continue.dev, VSCode Copilot Chat**, and any other OpenAI-compatible
tool.

---

## Table of contents

1. [Architecture](#architecture)  
2. [Prerequisites](#prerequisites)  
3. [Download the model](#download-the-model)  
4. [Configure environment](#configure-environment)  
5. [Build & run](#build--run)  
6. [API reference](#api-reference)  
7. [curl examples](#curl-examples)  
8. [Python examples](#python-examples)  
9. [Connect OpenWebUI](#connect-openwebui)  
10. [Connect LangChain](#connect-langchain)  
11. [Connect LiteLLM](#connect-litellm)  
12. [Performance tuning](#performance-tuning)  
13. [Troubleshooting](#troubleshooting)  

---

## Architecture

```
┌─────────────────────────────────────────────────────────┐
│  Docker Container                                        │
│                                                          │
│   FastAPI (port 8032)                                    │
│   ├── /health                                            │
│   ├── /v1/models                                         │
│   ├── /v1/chat/completions  ──┐                          │
│   └── /v1/completions        │                          │
│                               ▼                          │
│   BitnetRunner (singleton)                               │
│   └── subprocess: llama-cli  ◄──── /models/*.gguf        │
│         stdin  ← prompts                                  │
│         stdout → token stream                             │
└─────────────────────────────────────────────────────────┘
```

**Key design decisions:**

| Decision | Rationale |
|---|---|
| Persistent subprocess | Model stays loaded in RAM between requests — no per-request startup cost |
| asyncio Lock | Serialises concurrent requests without crashing the single-threaded C++ process |
| SSE streaming | Tokens reach the client as they are generated; no buffering |
| Multi-stage Dockerfile | Build tools (~3 GB) discarded; runtime image ~600 MB |

---

## Prerequisites

| Requirement | Minimum |
|---|---|
| Docker | 24+ |
| Docker Compose | v2.20+ |
| RAM | 8 GB (16 GB recommended) |
| CPU | Any x86-64 or ARM64 with AVX2 |
| Disk | 6 GB for model + 2 GB image |

---

## Download the model

The easiest way is to use the `huggingface-hub` CLI:

```bash
pip install huggingface-hub

# Download the official 1-bit Llama-3-8B GGUF
huggingface-cli download \
  microsoft/bitnet_b1_58-llama-3-8B-gguf \
  ggml-model-i2_s.gguf \
  --local-dir ./models \
  --local-dir-use-symlinks False
```

Then rename / symlink the file to match `MODEL_PATH`:

```bash
mv ./models/ggml-model-i2_s.gguf ./models/llama3-8b-1.58.gguf
```

Or set `MODEL_PATH=/models/ggml-model-i2_s.gguf` in your `.env`.

---

## Configure environment

```bash
cp .env.example .env
# Edit .env to taste
```

Key variables:

| Variable | Default | Description |
|---|---|---|
| `MODEL_PATH` | `/models/llama3-8b-1.58.gguf` | Path to GGUF inside the container |
| `MODEL_ID` | `llama-3-8b-1.58` | ID clients send in the `model` field |
| `THREADS` | `0` (auto) | CPU threads for inference |
| `CTX_SIZE` | `4096` | Context window tokens |
| `MAX_TOKENS_DEFAULT` | `512` | Default completion length |
| `PORT` | `8032` | Host port |
| `LOG_LEVEL` | `INFO` | `DEBUG \| INFO \| WARNING \| ERROR` |

---

## Build & run

### First-time build (compiles bitnet.cpp — takes 5–15 min)

```bash
docker compose build
```

### Start the server

```bash
docker compose up -d
```

### View logs

```bash
docker compose logs -f bitnet-server
```

### Stop

```bash
docker compose down
```

### Rebuild after code changes (fast, skips C++ compile)

```bash
docker compose build --no-cache bitnet-server
docker compose up -d
```

---

## API reference

### `GET /health`

```json
{"status": "ok", "model": "llama-3-8b-1.58", "uptime": 1719000000.0}
```

### `GET /v1/models`

```json
{
  "object": "list",
  "data": [
    {"id": "llama-3-8b-1.58", "object": "model", "owned_by": "local"}
  ]
}
```

### `POST /v1/chat/completions`

Full OpenAI chat schema.  Supports `stream: true`.

### `POST /v1/completions`

Full OpenAI text-completion schema.  Supports `stream: true`.

---

## curl examples

### Basic chat

```bash
curl http://localhost:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer local-key" \
  -d '{
    "model": "llama-3-8b-1.58",
    "messages": [{"role": "user", "content": "What is 2+2? Answer briefly."}],
    "max_tokens": 64
  }'
```

### Streaming chat

```bash
curl http://localhost:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer local-key" \
  --no-buffer \
  -d '{
    "model": "llama-3-8b-1.58",
    "messages": [{"role": "user", "content": "Tell me a joke."}],
    "stream": true
  }'
```

### Raw completion

```bash
curl http://localhost:8000/v1/completions \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer local-key" \
  -d '{
    "model": "llama-3-8b-1.58",
    "prompt": "The capital of France is",
    "max_tokens": 32
  }'
```

### List models

```bash
curl http://localhost:8000/v1/models \
  -H "Authorization: Bearer local-key"
```

---

## Python examples

### openai SDK (drop-in)

```python
from openai import OpenAI

client = OpenAI(
    base_url="http://localhost:8000/v1",
    api_key="local-key",           # any non-empty string
)

response = client.chat.completions.create(
    model="llama-3-8b-1.58",
    messages=[{"role": "user", "content": "Explain bitnet in one sentence."}],
    max_tokens=128,
)
print(response.choices[0].message.content)
```

### Streaming with the openai SDK

```python
from openai import OpenAI

client = OpenAI(base_url="http://localhost:8000/v1", api_key="local-key")

with client.chat.completions.stream(
    model="llama-3-8b-1.58",
    messages=[{"role": "user", "content": "Write a haiku about CPUs."}],
) as stream:
    for text in stream.text_stream:
        print(text, end="", flush=True)
print()
```

### httpx (no SDK dependency)

```python
import httpx, json

url = "http://localhost:8000/v1/chat/completions"
payload = {
    "model": "llama-3-8b-1.58",
    "messages": [{"role": "user", "content": "Hello!"}],
}
resp = httpx.post(url, json=payload, headers={"Authorization": "Bearer local-key"})
print(resp.json()["choices"][0]["message"]["content"])
```

---

## Connect OpenWebUI

1. Start OpenWebUI (e.g. via its official Docker image).
2. Go to **Settings → Connections → OpenAI API**.
3. Set **API Base URL** to `http://bitnet-server:8000/v1`  
   (use `http://host.docker.internal:8000/v1` if OpenWebUI runs on the host).
4. Set **API Key** to any non-empty value (e.g. `local-key`).
5. Click **Save** — the model `llama-3-8b-1.58` will appear automatically.

---

## Connect LangChain

```python
from langchain_openai import ChatOpenAI

llm = ChatOpenAI(
    model="llama-3-8b-1.58",
    openai_api_base="http://localhost:8000/v1",
    openai_api_key="local-key",
    streaming=True,
    temperature=0.7,
    max_tokens=512,
)

from langchain_core.messages import HumanMessage

response = llm.invoke([HumanMessage(content="Summarise the Turing test.")])
print(response.content)
```

---

## Connect LiteLLM

```python
import litellm

response = litellm.completion(
    model="openai/llama-3-8b-1.58",
    messages=[{"role": "user", "content": "Hello from LiteLLM!"}],
    api_base="http://localhost:8000/v1",
    api_key="local-key",
)
print(response.choices[0].message.content)
```

Or via the LiteLLM proxy config (`litellm_config.yaml`):

```yaml
model_list:
  - model_name: llama-3-8b-1.58
    litellm_params:
      model: openai/llama-3-8b-1.58
      api_base: http://localhost:8000/v1
      api_key: local-key
```

---

## Performance tuning

| Tip | How |
|---|---|
| Set `THREADS` explicitly | Avoid hyper-thread contention: set to physical core count |
| Increase `CTX_SIZE` | Larger context = more RAM; 2048 for low-memory machines |
| Use a faster CPU | AVX-512 machines (e.g. Intel Xeon) give 2-3× speedup |
| Bind to physical cores | Set `CPU_MAX` in `.env` to `(physical_cores - 1)` |
| Reduce `MAX_TOKENS_DEFAULT` | Shorter answers = faster round-trips |

---

## Troubleshooting

### Container exits immediately

Check logs: `docker compose logs bitnet-server`  
Most common cause: model file missing or wrong path.  
Verify: `ls -lh ./models/`

### `FileNotFoundError: Model file not found`

Ensure the GGUF file is inside `./models/` on the host and `MODEL_PATH` matches.

### Slow first request

The model is already loaded at startup (not on first request).  
If the first request is slow, check that the healthcheck is `ok` before sending.

### `503 Inference engine unavailable`

The subprocess crashed.  Check logs for C++ errors.  
Restart: `docker compose restart bitnet-server`

### Out of memory

Reduce `CTX_SIZE` (e.g. `2048`) or use a smaller model variant.

### Build fails on `cmake`

Ensure Docker has at least **4 GB RAM** and **2 CPU** allocated (Docker Desktop settings).
