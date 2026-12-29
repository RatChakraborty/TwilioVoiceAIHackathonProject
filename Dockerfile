FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /bin/uv
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
# The local model's engine is compiled here. The build machine's processor may differ from the one that
# runs it, so only common instructions are used.
RUN apt-get update && apt-get install -y --no-install-recommends build-essential cmake \
    && rm -rf /var/lib/apt/lists/*
ENV CMAKE_ARGS="-DGGML_NATIVE=OFF -DGGML_AVX2=ON -DGGML_FMA=ON -DGGML_F16C=ON"
RUN uv sync --frozen --no-dev --no-install-project --extra local
# The trained model named in model.json, checked against its fingerprint. This comes before the rest of
# the code, so the download is repeated only when the model changes.
COPY backend/hagglebot/get_model.py backend/hagglebot/model.json ./
RUN .venv/bin/python get_model.py /app/model.gguf && rm get_model.py model.json
COPY backend/hagglebot ./hagglebot
COPY --from=web /web/dist /app/frontend/dist
ENV PATH="/app/backend/.venv/bin:$PATH" DATABASE_PATH=/data/hagglebot.db OUTBOX_PATH=/data/outbox
VOLUME /data
# One worker only. Live calls are held in this process's memory.
CMD ["sh", "-c", "[ -f /app/model.gguf ] && export LOCAL_MODEL_PATH=/app/model.gguf; exec uvicorn hagglebot.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
