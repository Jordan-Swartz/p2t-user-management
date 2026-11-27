# p2t-user-management

Containerized user-records REST API for the P2T Coding Challenge, built with
FastAPI, PostgreSQL 17 and Python 3.12. This README covers the current stage
only: the PostgreSQL-backed Docker Compose stack, the complete user CRUD API
with birth-state filtering, health/readiness checks, structured logging and
CI. Authentication and the browser UI are added in later stages. This
pre-authentication stage is for local use with synthetic data only.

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

| Request                          | Success                                            | Errors |
| -------------------------------- | -------------------------------------------------- | ------ |
| `POST /api/users`                | `201`, created record, `Location: /api/users/{id}` | `422` invalid body or malformed JSON |
| `GET /api/users`                 | `200`, array of records ordered by ID (`[]` if none) | |
| `GET /api/users?birth_state=AZ`  | `200`, only records born in that state (`[]` if none) | `422` invalid state |
| `GET /api/users/{id}`            | `200`, record                                      | `404` missing, `422` invalid ID |
| `PUT /api/users/{id}`            | `200`, replaced record with the same ID            | `404` missing, `422` invalid ID or body |
| `DELETE /api/users/{id}`         | `204`, empty body                                  | `404` missing or already deleted, `422` invalid ID |
| `GET /healthz`                   | `200 {"status":"ok"}` while the process runs       | |
| `GET /readyz`                    | `200 {"status":"ok"}` when the database answers    | `503 {"status":"unavailable"}` |

Body rules (POST and PUT): exactly `name`, `age` and `birth_state`, all
required, because PUT is a full replacement; unknown fields (including `id`)
are rejected. `name` is trimmed and must be 1 to 120 characters. `age` must be
a JSON integer from 0 to 130 (not a string, boolean or float). `birth_state` is
trimmed and upper-cased, and must be one of the 50 U.S. state abbreviations;
the `birth_state` filter is normalized the same way (`?birth_state=%20az`
matches `AZ`). IDs are positive integers up to 2147483647. Validation errors
return `{"detail": [{"loc": [...], "msg": "...", "type": "..."}]}` without
echoing submitted values; missing records return `404 {"detail":"User not found"}`;
if the database cannot be reached (connection refused or lost, server shutting
down, no pooled connection free in time) any `/api/users` route returns
`503 {"detail": "Service temporarily unavailable"}`, and a retry may succeed;
any other unexpected failure returns `500 {"detail": "Internal server error"}`.
Neither body reveals the cause; the log line with the same `X-Request-ID` has
the exception types and code locations.

Full lifecycle against `docker compose up --build` (IDs assume an empty database):

```bash
API=http://127.0.0.1:8000/api/users

curl -i -X POST $API -H 'Content-Type: application/json' \
  -d '{"name": "Avery Brooks", "age": 31, "birth_state": "az"}'
# 201 Created, Location: /api/users/1
# {"id":1,"name":"Avery Brooks","age":31,"birth_state":"AZ"}

curl -i -X POST $API -H 'Content-Type: application/json' \
  -d '{"name": "Jordan Lee", "age": 45, "birth_state": "TX"}'
# 201 Created, Location: /api/users/2

curl -i $API                        # 200 [{"id":1,...,"birth_state":"AZ"},{"id":2,...,"birth_state":"TX"}]
curl -i "$API?birth_state=tx"       # 200 [{"id":2,"name":"Jordan Lee","age":45,"birth_state":"TX"}]
curl -i "$API?birth_state=WY"       # 200 []
curl -i "$API?birth_state=ZZ"       # 422, loc ["query","birth_state"]
curl -i $API/1                      # 200 {"id":1,"name":"Avery Brooks","age":31,"birth_state":"AZ"}

curl -i -X PUT $API/1 -H 'Content-Type: application/json' \
  -d '{"name": "Avery Lee", "age": 32, "birth_state": "CO"}'
# 200 {"id":1,"name":"Avery Lee","age":32,"birth_state":"CO"}

curl -i -X DELETE $API/1            # 204 No Content, empty body
curl -i $API/1                      # 404 {"detail":"User not found"}
curl -i -X DELETE $API/1            # 404 (repeated delete)

# invalid input: 422 with field locations only
curl -i -X POST $API -H 'Content-Type: application/json' -d '{"name": "x", "age": "31", "birth_state": "ZZ"}'
curl -i -X PUT $API/2 -H 'Content-Type: application/json' -d '{"name": "Jordan Lee"}'   # partial body
curl -i -X POST $API -H 'Content-Type: application/json' -d '{"name": "Avery"'          # malformed JSON
curl -i $API/0                      # invalid ID
curl -i http://127.0.0.1:8000/readyz   # 200, or 503 while the database is down
# while the database is down (docker compose stop db), $API also returns
# 503 {"detail":"Service temporarily unavailable"}; /healthz stays 200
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
uv run --locked uvicorn --factory backend.main:create_app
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

Lint, format and unit tests (no database or Docker needed). Unit tests ignore
your shell's `DATABASE_URL`/`APP_NAME` and any `.env` file, so they give the
same result on every machine:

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

HTTP smoke check against the production image: health and readiness, then
the full create, list, filter, replace and delete lifecycle with its 404 and
422 cases. It is bounded (per-request and readiness time limits), sends only
synthetic data and deletes the records it created, even when a step fails:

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
  errors.py        domain errors, the JSON error contract, database-outage detection
  middleware.py    request IDs, per-request log line, safe 503/500
  logging_config.py JSON stdout logging with sanitized exceptions
  us_states.py     the 50 accepted U.S. state abbreviations
  routes/health.py GET /healthz liveness, GET /readyz database readiness
  routes/users.py  /api/users create, list/filter, get, replace, delete (thin HTTP layer)
  services/user_service.py user operations and transaction boundaries
migrations/        Alembic environment and revisions (alembic.ini at the root)
docker/            container entrypoint (migrate, then start Uvicorn)
Dockerfile         locked dependency install + non-root runtime image
compose.yaml       db + api stack, plus db-test + test under the `test` profile
scripts/smoke.sh   bounded real-HTTP smoke check (used by CI)
tests/
  conftest.py      shared notes on how each suite gets its configuration
  unit/            fast tests with no external services; unit/conftest.py hides
                   your shell's settings variables and .env from every test
  integration/     TestClient + real PostgreSQL (Compose `test` profile):
                   test_users_api.py (create/read, schema, migrations),
                   test_users_crud.py (list/filter/PUT/DELETE, rollback, 500, 503)
```
