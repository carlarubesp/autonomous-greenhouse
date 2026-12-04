# Build context: repository root (see docker-compose.yml).

# --- Build stage: resolve and install dependencies with uv -------------------
FROM python:3.12-slim AS build

COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv

# Dependencies first (including the shared package), so this layer is cached
# until the lockfile or the shared package changes.
WORKDIR /src
COPY pyproject.toml uv.lock ./
COPY common/ common/
COPY managed-resources/pyproject.toml managed-resources/
RUN uv sync --frozen --no-dev --no-editable --package greenhouse-simulator

# --- Runtime stage: only Python, the virtual environment and the code --------
FROM python:3.12-slim

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin app

COPY --from=build /opt/venv /opt/venv
WORKDIR /app
COPY managed-resources/ .

USER app

CMD ["python", "greenhouse.py"]
