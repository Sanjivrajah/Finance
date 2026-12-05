FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN pip install --no-cache-dir uv==0.9.5 && uv sync --locked --no-dev
COPY server.py finance_oauth.py ./

CMD ["/app/.venv/bin/python", "server.py", "--http"]
