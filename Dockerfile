FROM ghcr.io/astral-sh/uv:0.11.21 AS uv
FROM python:3.12-slim

ENV UV_PYTHON_DOWNLOADS=never \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app
COPY --from=uv /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
COPY agents/pyproject.toml agents/pyproject.toml
COPY backend/pyproject.toml backend/pyproject.toml
COPY agents/src/ agents/src/
COPY backend/src/ backend/src/
COPY backend/alembic.ini backend/alembic.ini
COPY backend/migrations/ backend/migrations/
RUN uv sync --locked --no-dev --all-packages --no-editable

RUN useradd --uid 10001 --user-group --no-create-home finance \
    && install -d -o finance -g finance /app/uploads
USER finance
EXPOSE 8000
CMD ["uvicorn", "backend.app:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-keep-alive", "65", "--proxy-headers", "--forwarded-allow-ips=*"]
