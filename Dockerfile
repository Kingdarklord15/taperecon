# TapeRecon API + UI. Serves the committed demo bundle and runs the pipeline on the committed sample.
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY taperecon ./taperecon
COPY migrations ./migrations
COPY alembic.ini ./
COPY scripts ./scripts
COPY data/sample ./data/sample
COPY data/rules ./data/rules
COPY demo ./demo
COPY docs/gold ./docs/gold
RUN uv sync --frozen --no-dev
EXPOSE 8000
CMD ["sh", "-c", "uv run --no-sync uvicorn taperecon.api.app:app --host 0.0.0.0 --port ${PORT:-8000}"]
