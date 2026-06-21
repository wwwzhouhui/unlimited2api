# ---- Stage 1: Build the React admin UI ----
FROM node:22-slim AS admin-ui-build

WORKDIR /admin-ui

COPY admin-ui/package*.json ./
RUN npm ci

COPY admin-ui/ ./
RUN npm run build

# ---- Stage 2: Python runtime ----
FROM python:3.11-slim

LABEL maintainer="unlimited2api"
LABEL version="0.2.0"
LABEL description="OpenAI/Anthropic-compatible forwarding gateway for unlimited.surf with admin UI"

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml .
RUN pip install --no-cache-dir . -i https://pypi.tuna.tsinghua.edu.cn/simple/

COPY app/ ./app/
COPY --from=admin-ui-build /admin-static ./admin-static

RUN mkdir -p /app/data \
    && useradd -m -u 1000 appuser \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

ENV PYTHONUNBUFFERED=1
ENV HOST=0.0.0.0
ENV PORT=8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:${PORT:-8000}/health || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
