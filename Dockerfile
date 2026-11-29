# -----------------------------------------------------------------------------
# Dockerfile
# -----------------------------------------------------------------------------
#
# Images for the P2T user-records API: the production runtime (default) and
# the integration-test runner.
#
# Stages:
#   frontend   compile the React app without tenant settings or credentials
#   deps       install the locked runtime dependencies into /app/.venv with uv
#   test-deps  deps + the dev group (pytest, HTTP test client)
#   test       integration-test runner used by the Compose `test` profile;
#              never published, and nothing from it reaches `runtime`
#   runtime    slim Python image with only the venv, the app code and
#              migrations; runs as an unprivileged user (default build target)
#
# Container start (docker/entrypoint.sh):
#   1. alembic upgrade head   (a failed migration exits non-zero: no API starts)
#   2. exec uvicorn on 0.0.0.0:8000 inside the container
#      (Compose publishes it on the host's loopback interface only)
# -----------------------------------------------------------------------------

# same interpreter line as .python-version
ARG PYTHON_IMAGE=python:3.12-slim

FROM node:24-bookworm-slim AS frontend
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/index.html ./
COPY frontend/src ./src
COPY frontend/public ./public
RUN npm run build

# --- deps: locked dependency install ----------------------------------------
FROM ${PYTHON_IMAGE} AS deps

# keep in step with UV_VERSION in .github/workflows/ci.yml
ARG UV_VERSION=0.11.32
RUN python -m pip install --no-cache-dir "uv==${UV_VERSION}"

# compile bytecode at build time; copy (not hardlink) files into the venv;
# use the image's Python instead of downloading another one
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
# --locked fails the build if uv.lock is stale; --no-dev keeps test tools out
RUN uv sync --locked --no-dev --no-cache

# --- test-deps / test: integration-test runner -------------------------------
FROM deps AS test-deps
RUN uv sync --locked --no-cache

FROM ${PYTHON_IMAGE} AS test
ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app
WORKDIR /app
COPY --from=test-deps /app/.venv /app/.venv
COPY pyproject.toml alembic.ini ./
COPY migrations ./migrations
COPY backend ./backend
COPY tests ./tests
USER app
# the cache plugin would try to write .pytest_cache into the read-only /app
CMD ["pytest", "-m", "integration", "-p", "no:cacheprovider"]

# --- runtime: what actually runs --------------------------------------------
FROM ${PYTHON_IMAGE} AS runtime

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# fixed, unprivileged UID/GID with no login shell and no home directory
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app

WORKDIR /app
COPY --from=frontend /ui/dist /app/frontend/dist
COPY --from=deps /app/.venv /app/.venv
COPY alembic.ini ./
COPY migrations ./migrations
COPY backend ./backend
COPY docker/entrypoint.sh /usr/local/bin/entrypoint.sh

# files stay root-owned, so the app user can read but not modify them
USER app

EXPOSE 8000
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
