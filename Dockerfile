FROM python:3.12-slim AS backend-base

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/backend

RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml ./
COPY backend ./backend

RUN pip install --no-cache-dir .

FROM backend-base AS backend-test

RUN pip install --no-cache-dir -e ".[dev]"
