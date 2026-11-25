# p2t-user-management

Containerized user-records REST API for the P2T Coding Challenge, built with
FastAPI and Python 3.12. This README covers the current stage only: the project
foundation, a liveness endpoint and CI. Database, Docker, user endpoints,
authentication and the browser UI are added in later stages.

## Prerequisites

- [uv](https://docs.astral.sh/uv/) 0.11 or newer (CI pins 0.11.32)
- Python 3.12 (uv installs it automatically if it is missing)

## Install

```bash
uv sync --locked
```

## Run the API locally

```bash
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

| Variable   | Default                   | Purpose                        |
| ---------- | ------------------------- | ------------------------------ |
| `APP_NAME` | `P2T User Management API` | API title in the OpenAPI docs (1 to 100 characters) |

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
  routes/health.py GET /healthz liveness check
tests/
  unit/            fast tests with no external services
```
