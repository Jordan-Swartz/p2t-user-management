# p2t-user-management

Containerized user-records REST API for the P2T Coding Challenge, built with
FastAPI, PostgreSQL 17 and Python 3.12. This README covers the current stage
only: the project foundation, CI, the PostgreSQL schema and migrations, and
the Docker Compose stack. User endpoints, authentication and the browser UI are
added in later stages.

## Prerequisites

- Docker with the Compose plugin (for the containerized stack)
- [uv](https://docs.astral.sh/uv/) 0.11 or newer (CI pins 0.11.32), for local
  development without Docker
- Python 3.12 (uv installs it automatically if it is missing)

## Run with Docker Compose

```bash
docker compose up --build
```

This starts two containers: `db` (PostgreSQL 17, data in the named volume
`pgdata`, port not published to the host) and `api`. The API container waits
for the database health check, applies the migrations, then serves on
`http://127.0.0.1:8000` (loopback only). If a migration fails, the API
container exits instead of starting.

```bash
curl -i http://127.0.0.1:8000/healthz
docker compose down        # stop; the pgdata volume and its records remain
docker compose down -v     # stop and delete the volume (all records)
```

The Compose file has development-only default database credentials. To
change them, copy `.env.example` to `.env` (untracked) and edit it. This
pre-authentication stage is for local use with synthetic data only.

## Install

```bash
uv sync --locked
```

## Run the API locally

The API needs a PostgreSQL 17 database. Point `DATABASE_URL` at it, apply the
migrations, then start Uvicorn:

```bash
export DATABASE_URL='postgresql+psycopg://USER:PASSWORD@127.0.0.1:5432/DBNAME'
uv run --locked alembic upgrade head
uv run --locked uvicorn backend.main:app
```

Uvicorn listens on `http://127.0.0.1:8000` by default. In another terminal:

```bash
curl -i http://127.0.0.1:8000/healthz
# HTTP/1.1 200 OK ... {"status":"ok"}
```

Interactive API docs are at `http://127.0.0.1:8000/docs`.

### Configuration

Settings are read from environment variables, or from an untracked `.env` file
in the repository root. Invalid values stop the app at startup.

| Variable       | Default                   | Purpose                        |
| -------------- | ------------------------- | ------------------------------ |
| `APP_NAME`     | `P2T User Management API` | API title in the OpenAPI docs (1 to 100 characters) |
| `DATABASE_URL` | none (required)           | SQLAlchemy URL, must use `postgresql+psycopg://` and name a database |

## Lint, format and test

```bash
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest -m 'not integration'
```

The same commands run in GitHub Actions on every pull request and every push to
`main` (`.github/workflows/ci.yml`).

## Project layout

```text
backend/
  main.py          app factory and router wiring (uvicorn entry point)
  settings.py      validated environment settings
  db.py            engine, request-scoped sessions, connectivity check
  models.py        SQLAlchemy model for the users table
  us_states.py     the 50 accepted U.S. state abbreviations
  routes/health.py GET /healthz liveness check
migrations/        Alembic environment and revisions (alembic.ini at the root)
docker/            container entrypoint (migrate, then start Uvicorn)
Dockerfile         locked dependency install + non-root runtime image
compose.yaml       db + api stack
tests/
  conftest.py      shared setup (placeholder DATABASE_URL for unit tests)
  unit/            fast tests with no external services
```
