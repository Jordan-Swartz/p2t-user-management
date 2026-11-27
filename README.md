# p2t-user-management

Containerized user-records REST API for the P2T Coding Challenge, built with
FastAPI, PostgreSQL 17 and Python 3.12. This README covers the current stage
only: the PostgreSQL-backed Docker Compose stack, the first API slice (create
and fetch a user), health/readiness checks, structured logging and CI. The
remaining CRUD endpoints, authentication and the browser UI are added in later
stages. This pre-authentication stage is for local use with synthetic data only.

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

## API (current stage)

| Request                | Success                                         | Errors |
| ---------------------- | ----------------------------------------------- | ------ |
| `POST /api/users`      | `201`, created record, `Location: /api/users/{id}` | `422` invalid body or malformed JSON |
| `GET /api/users/{id}`  | `200`, record                                   | `404` missing, `422` invalid ID |
| `GET /healthz`         | `200 {"status":"ok"}` while the process runs    | |
| `GET /readyz`          | `200 {"status":"ok"}` when the database answers | `503 {"status":"unavailable"}` |

Body rules: exactly `name`, `age` and `birth_state`; unknown fields (including
`id`) are rejected. `name` is trimmed and must be 1 to 120 characters. `age` must
be a JSON integer from 0 to 130 (not a string, boolean or float). `birth_state`
is trimmed and upper-cased, and must be one of the 50 U.S. state abbreviations.
Validation errors return `{"detail": [{"loc": [...], "msg": "...", "type": "..."}]}`
without echoing submitted values; unexpected failures return
`500 {"detail": "Internal server error"}`.

```bash
curl -i -X POST http://127.0.0.1:8000/api/users \
  -H 'Content-Type: application/json' \
  -d '{"name": "Avery Brooks", "age": 31, "birth_state": "az"}'
# HTTP/1.1 201 Created, Location: /api/users/1
# {"id":1,"name":"Avery Brooks","age":31,"birth_state":"AZ"}

curl -i http://127.0.0.1:8000/api/users/1      # 200 and the record
curl -i http://127.0.0.1:8000/api/users/999    # 404 {"detail":"User not found"}
curl -i http://127.0.0.1:8000/readyz           # 200, or 503 while the database is down
```

Every response carries a server-generated `X-Request-ID` header. The API logs
one JSON line per request to stdout (`docker compose logs api`) with that ID,
the method, the route template (for example `/api/users/{user_id}`), the status
and the duration. Logs never include request bodies, query strings, headers or
SQL parameters; unexpected exceptions are logged as their type and code
locations only. Interactive docs: `http://127.0.0.1:8000/docs`.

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

Lint, format and unit tests (no database or Docker needed):

```bash
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest -m 'not integration'
```

Integration tests run the API through FastAPI's TestClient against a real,
disposable PostgreSQL 17 (`db-test`, data in memory) in a separate Compose
project, so they never touch the `db` service or the `pgdata` volume:

```bash
docker compose -p p2t-test --profile test run --build --rm test
docker compose -p p2t-test --profile test down -v   # remove db-test afterwards
```

The suite applies the Alembic migrations itself, empties the `users` table
before every test, and refuses to run unless `DATABASE_URL` names a database
ending in `_test`. The command can be repeated; running `pytest` without
`-m 'not integration'` outside that container fails the integration tests with
that explanation.

HTTP smoke check against the production image (bounded; synthetic data only):

```bash
docker compose -p p2t-smoke up --build --detach --wait --wait-timeout 120
scripts/smoke.sh
docker compose -p p2t-smoke down -v
```

GitHub Actions (`.github/workflows/ci.yml`) runs these on every pull request and
every push to `main`, in three jobs: lint, format and unit tests; the
integration suite; and the image build with the HTTP smoke check. The Docker
jobs always tear their Compose project down, even when a step fails.

## Project layout

```text
backend/
  main.py          app factory and router wiring (uvicorn entry point)
  settings.py      validated environment settings
  db.py            engine, request-scoped sessions, connectivity check
  models.py        SQLAlchemy model for the users table
  schemas.py       request/response bodies and input validation
  errors.py        domain errors and the JSON error contract
  middleware.py    request IDs, per-request log line, safe 500
  logging_config.py JSON stdout logging with sanitized exceptions
  us_states.py     the 50 accepted U.S. state abbreviations
  routes/health.py GET /healthz liveness, GET /readyz database readiness
  routes/users.py  POST /api/users, GET /api/users/{id} (thin HTTP layer)
  services/user_service.py user operations and transaction boundaries
migrations/        Alembic environment and revisions (alembic.ini at the root)
docker/            container entrypoint (migrate, then start Uvicorn)
Dockerfile         locked dependency install + non-root runtime image
compose.yaml       db + api stack, plus db-test + test under the `test` profile
scripts/smoke.sh   bounded real-HTTP smoke check (used by CI)
tests/
  conftest.py      shared setup (placeholder DATABASE_URL for unit tests)
  unit/            fast tests with no external services
  integration/     TestClient + real PostgreSQL (Compose `test` profile)
```
