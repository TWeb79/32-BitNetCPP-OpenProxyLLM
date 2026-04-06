# =============================================================================
# Stage 1 – builder
#   Compiles bitnet.cpp from source.  All build deps stay in this layer.
# =============================================================================
FROM ubuntu:22.04 AS builder

ARG DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        cmake \
        git \
        wget \
        ca-certificates \
        libopenblas-dev \
        python3 \
        python3-pip \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build

# Clone bitnet.cpp (which bundles llama.cpp)
RUN git clone --depth 1 https://github.com/microsoft/BitNet.git bitnet.cpp

WORKDIR /build/bitnet.cpp

# Install Python deps needed by bitnet's setup script
RUN pip3 install --no-cache-dir torch==2.2.1+cpu --index-url https://download.pytorch.org/whl/cpu \
    && pip3 install --no-cache-dir \
        numpy \
        huggingface_hub \
        transformers \
        gguf

# Build llama-cli (the inference binary) with OpenBLAS for CPU performance
RUN cmake -B build \
        -DCMAKE_BUILD_TYPE=Release \
        -DLLAMA_BLAS=ON \
        -DLLAMA_BLAS_VENDOR=OpenBLAS \
        -DLLAMA_NATIVE=OFF \
    && cmake --build build --config Release -j"$(nproc)" --target llama-cli

# Verify the binary exists
RUN test -f build/bin/llama-cli && echo "✓ llama-cli built successfully"


# =============================================================================
# Stage 2 – runtime
#   Minimal image: Python + FastAPI + the compiled binary only.
# =============================================================================
FROM ubuntu:22.04 AS runtime

ARG DEBIAN_FRONTEND=noninteractive

# Runtime libraries only (no build tools)
RUN apt-get update && apt-get install -y --no-install-recommends \
        libopenblas0 \
        python3 \
        python3-pip \
        curl \
    && rm -rf /var/lib/apt/lists/*

# Copy compiled binary from builder
COPY --from=builder /build/bitnet.cpp/build/bin/llama-cli /app/bitnet.cpp/build/bin/llama-cli
RUN chmod +x /app/bitnet.cpp/build/bin/llama-cli

# Install Python application dependencies
COPY requirements.txt /tmp/requirements.txt
RUN pip3 install --no-cache-dir -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

# Copy application source
COPY app/ /app/

# Models directory (mount a volume here in production)
RUN mkdir -p /models

WORKDIR /app

EXPOSE 8000

# Healthcheck – polls /health every 30 s
HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD curl -sf http://localhost:8000/health || exit 1

ENV HOST=0.0.0.0 \
    PORT=8000 \
    LOG_LEVEL=INFO \
    THREADS=0 \
    CTX_SIZE=4096 \
    MAX_TOKENS_DEFAULT=512 \
    BITNET_BIN=/app/bitnet.cpp/build/bin/llama-cli \
    MODEL_PATH=/models/llama3-8b-1.58.gguf \
    MODEL_ID=llama-3-8b-1.58 \
    PYTHONUNBUFFERED=1

CMD ["python3", "main.py"]
