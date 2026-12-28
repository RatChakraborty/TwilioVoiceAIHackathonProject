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
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/hagglebot ./hagglebot
COPY --from=web /web/dist /app/frontend/dist
ENV PATH="/app/backend/.venv/bin:$PATH" DATABASE_PATH=/data/hagglebot.db OUTBOX_PATH=/data/outbox
VOLUME /data
# One worker only. Live calls are held in this process's memory.
CMD ["sh", "-c", "uvicorn hagglebot.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
