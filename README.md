# p2t-user-management

Manage synthetic user records through a React interface or the FastAPI REST API.
Docker Compose runs the UI and API on the same origin and stores records in PostgreSQL 17.
Auth0 Universal Login authenticates reviewers. FastAPI checks permissions on every user request.

## Prerequisites

- Docker with the Compose plugin (for the containerized stack)
- [uv](https://docs.astral.sh/uv/) 0.11 or newer (CI pins 0.11.32), for local
  development without Docker
- Python 3.12 (uv installs it automatically if it is missing)

## Run with Docker Compose

### Recommended: the published image

Run the released, CI-verified image from GHCR. Nothing is built locally and
no registry login is needed:

```bash
git clone https://github.com/Jordan-Swartz/p2t-user-management.git
cd p2t-user-management
docker compose -f compose.yaml -f compose.release.yaml up
```

`compose.release.yaml` pins the verified image by digest
(`ghcr.io/jordan-swartz/p2t-user-management@sha256:0506e6f2…8810`, built from
commit `712b845`, for `linux/amd64` and `linux/arm64`). Check the running
image's source commit with
`docker compose -f compose.yaml -f compose.release.yaml exec api printenv APP_REVISION`.
To run another image, set `P2T_IMAGE` (export it or put it in `.env`).
Releases, rollback and hosted-deployment settings are in
[docs/deployment.md](docs/deployment.md).

### Build from source

```bash
docker compose up --build
```

Both commands use the same Compose project (`p2t`) and therefore the same
containers and `pgdata` volume, so run one at a time; records created with one
are visible to the other. Use `docker compose down -v` first, or add
`-p <another-name>`, for a separate empty database.

Open [the user directory](http://127.0.0.1:8000) and choose **Sign in**.
Use the Administrator or Viewer account provided privately. Both
`http://127.0.0.1:8000` and `http://localhost:8000` are registered with Auth0.
Use the same origin throughout a session.

Compose supplies the public reviewer settings on first start.

| Setting | Value |
| ------- | ----- |
| `AUTH0_DOMAIN` | `dev-mwbwrg14mkwp65gz.us.auth0.com` |
| `AUTH0_AUDIENCE` | `https://p2t-user-management/api` |
| `AUTH0_SPA_CLIENT_ID` | `FhO0DQMKfZ5ZtLynAxWlUVgau22avwhn` |
| Postman client ID (public PKCE client, no secret) | `mbpOJ99JCLaux3ed6775j2Df9vL6cvBw` |

To use another tenant, set all three Auth0 variables in the environment or an untracked
`.env` (copy `.env.example`). An empty or invalid value stops the API at
startup; there is no unauthenticated mode.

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
change them, edit the same `.env`. The API is published on `127.0.0.1` only.

## Install

```bash
uv sync --locked
```

## Browser interface

The directory shows records returned by the API. Use **All birth states** to filter.
Administrators can add, edit and delete records. Viewers can read and filter them.
Canceling a deletion keeps the record. A successful write reloads the active filter,
and a failed form submission keeps its input so you can correct it.

The browser fetches `/ui-config.json` at startup. The Auth0 React SDK uses
Authorization Code with PKCE, keeps access tokens in memory and requests no
refresh token. Reloading asks the SDK to recover the Auth0 session. Browsers that
block the session cookie may prompt for sign-in again. **Log out** returns to
the same local origin. For local frontend checks see [the frontend README](frontend/README.md).

## API

Every `/api/users` request needs `Authorization: Bearer <Auth0 access token>`
with the permission shown. The Auth0 **Viewer** role grants `read:users`; the
**Administrator** role grants all three.

| Request                          | Permission     | Success                                            | Errors |
| -------------------------------- | -------------- | -------------------------------------------------- | ------ |
| `POST /api/users`                | `write:users`  | `201`, created record, `Location: /api/users/{id}` | `422` invalid body or malformed JSON |
| `GET /api/users`                 | `read:users`   | `200`, array of records ordered by ID (`[]` if none) | |
| `GET /api/users?birth_state=AZ`  | `read:users`   | `200`, only records born in that state (`[]` if none) | `422` invalid state |
| `GET /api/users/{id}`            | `read:users`   | `200`, record                                      | `404` missing, `422` invalid ID |
| `PUT /api/users/{id}`            | `write:users`  | `200`, replaced record with the same ID            | `404` missing, `422` invalid ID or body |
| `DELETE /api/users/{id}`         | `delete:users` | `204`, empty body                                  | `404` missing or already deleted, `422` invalid ID |
| `GET /healthz`                   | public         | `200 {"status":"ok"}` while the process runs       | |
| `GET /readyz`                    | public         | `200 {"status":"ok"}` when the database answers    | `503 {"status":"unavailable"}` |

Access errors on every `/api/users` route:

| Status | Body | When |
| ------ | ---- | ---- |
| `401` | `{"detail":"Not authenticated"}` | no `Authorization: Bearer` header |
| `401` | `{"detail":"Invalid access token"}` | bad signature, not RS256, wrong issuer or audience (including ID tokens), expired, missing claims, unknown signing key |
| `403` | `{"detail":"Insufficient permissions"}` | valid token without the route's permission (for example a Viewer on POST, PUT or DELETE) |
| `503` | `{"detail":"Service temporarily unavailable"}` | Auth0's signing keys cannot be fetched and no usable cached key exists; the request is never authorized |

401 and 403 responses carry a `WWW-Authenticate: Bearer` header. Tokens are
verified against `https://<AUTH0_DOMAIN>/.well-known/jwks.json` (keys cached
for 10 minutes; an unknown key ID triggers at most one refetch per 30 seconds;
during an Auth0 outage cached keys keep working for up to an hour). Logging
out of Auth0 does not revoke an access token that was already issued; it stays
valid until it expires. `/docs`, `/openapi.json`, `/healthz` and `/readyz`
need no token. There is no switch that turns authentication off.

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

### Getting an access token

Postman (recommended for reviewers): import
`postman/user-management.postman_collection.json` (its `auth0Domain`,
`auth0Audience` and `auth0PostmanClientId` variables are preset to the values
above), open the collection's
**Authorization** tab (OAuth 2.0, Authorization Code with PKCE, S256,
*Authorize using browser*, audience sent with the authorization request), click
**Get New Access Token**, sign in on the Auth0 page with the reviewer account
you were given (shared privately), then
**Use Token**. Every request inherits it; **Create user** saves the new ID for
the requests after it. When the token expires the API answers 401: get a new
one. Do not export or share the collection with a token in it.

cURL: keep a privately obtained access token in an environment variable, and
never echo it or paste it into notes or logs:

```bash
read -rs ACCESS_TOKEN && export ACCESS_TOKEN    # paste the token; it is not shown
curl -i -H "Authorization: Bearer $ACCESS_TOKEN" http://127.0.0.1:8000/api/users
AUTH=(-H "Authorization: Bearer $ACCESS_TOKEN")  # shorthand used below
```

Full lifecycle with an Administrator token against `docker compose up --build`
(IDs assume an empty database):

```bash
API=http://127.0.0.1:8000/api/users
curl -i $API                        # 401 {"detail":"Not authenticated"} (no token)

curl -i "${AUTH[@]}" -X POST $API -H 'Content-Type: application/json' \
  -d '{"name": "Avery Brooks", "age": 31, "birth_state": "az"}'
# 201 Created, Location: /api/users/1
# {"id":1,"name":"Avery Brooks","age":31,"birth_state":"AZ"}

curl -i "${AUTH[@]}" -X POST $API -H 'Content-Type: application/json' \
  -d '{"name": "Jordan Lee", "age": 45, "birth_state": "TX"}'
# 201 Created, Location: /api/users/2

curl -i "${AUTH[@]}" $API                        # 200 [{"id":1,...,"birth_state":"AZ"},{"id":2,...,"birth_state":"TX"}]
curl -i "${AUTH[@]}" "$API?birth_state=tx"       # 200 [{"id":2,"name":"Jordan Lee","age":45,"birth_state":"TX"}]
curl -i "${AUTH[@]}" "$API?birth_state=WY"       # 200 []
curl -i "${AUTH[@]}" "$API?birth_state=ZZ"       # 422, loc ["query","birth_state"]
curl -i "${AUTH[@]}" $API/1                      # 200 {"id":1,"name":"Avery Brooks","age":31,"birth_state":"AZ"}

curl -i "${AUTH[@]}" -X PUT $API/1 -H 'Content-Type: application/json' \
  -d '{"name": "Avery Lee", "age": 32, "birth_state": "CO"}'
# 200 {"id":1,"name":"Avery Lee","age":32,"birth_state":"CO"}

curl -i "${AUTH[@]}" -X DELETE $API/1            # 204 No Content, empty body
curl -i "${AUTH[@]}" $API/1                      # 404 {"detail":"User not found"}
curl -i "${AUTH[@]}" -X DELETE $API/1            # 404 (repeated delete)

# invalid input: 422 with field locations only
curl -i "${AUTH[@]}" -X POST $API -H 'Content-Type: application/json' -d '{"name": "x", "age": "31", "birth_state": "ZZ"}'
curl -i "${AUTH[@]}" -X PUT $API/2 -H 'Content-Type: application/json' -d '{"name": "Jordan Lee"}'   # partial body
curl -i "${AUTH[@]}" -X POST $API -H 'Content-Type: application/json' -d '{"name": "Avery"'          # malformed JSON
curl -i "${AUTH[@]}" $API/0                      # invalid ID
curl -i http://127.0.0.1:8000/readyz   # 200, or 503 while the database is down
# with a Viewer token, reads work and writes are refused:
#   POST/PUT/DELETE -> 403 {"detail":"Insufficient permissions"}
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

The API needs a PostgreSQL 17 database and the Auth0 values. Point
`DATABASE_URL` at the database, apply the migrations, then start Uvicorn:

```bash
export DATABASE_URL='postgresql+psycopg://USER:PASSWORD@127.0.0.1:5432/DBNAME'
export AUTH0_DOMAIN='dev-mwbwrg14mkwp65gz.us.auth0.com' AUTH0_AUDIENCE='https://p2t-user-management/api'
uv run --locked alembic upgrade head
uv run --locked uvicorn --factory backend.main:create_app --no-access-log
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
| `AUTH0_DOMAIN` | none (required; Compose supplies the reviewer tenant) | Auth0 tenant (or custom domain) host name only; the issuer `https://<domain>/` and JWKS URL are derived from it |
| `AUTH0_AUDIENCE` | none (required; Compose supplies the reviewer API) | Identifier of the Auth0 API the tokens must be issued for |
| `AUTH0_SPA_CLIENT_ID` | Compose supplies the reviewer SPA | Public client ID for browser sign-in. Optional for API-only development. |

Migrations (`alembic upgrade head`) read the same settings, so they need the
Auth0 values too.

## Lint, format and test

Lint, format and unit tests (no database, Docker or Auth0 needed). Unit tests
ignore your shell's settings variables and any `.env` file, so they give the
same result on every machine:

```bash
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest -m 'not integration'
```

Integration tests run the API through FastAPI's TestClient, and through a
real Uvicorn server on a loopback port, against a real, disposable
PostgreSQL 17 (`db-test`, data in memory) in a separate Compose project, so
they never touch the `db` service or the `pgdata` volume:

```bash
docker compose -p p2t-test --profile test run --build --rm test
docker compose -p p2t-test --profile test down -v   # remove db-test afterwards
```

Auth tests (unit and integration) sign their own RS256 tokens with RSA keys
generated in memory for the run (`tests/support/tokens.py`) and hand the
public keys to the real verifier through `create_app(key_resolver=...)`. They
never contact Auth0, need no credentials, and none of this code is in the
runtime image (it does not copy `tests/`). The suite applies the Alembic migrations itself, empties the `users` table
before every test, and refuses to run unless `DATABASE_URL` names a database
ending in `_test`. The command can be repeated; running `pytest` without
`-m 'not integration'` outside that container fails the integration tests with
that explanation.

HTTP smoke check against the production image covers the root HTML, compiled script and stylesheet, public runtime configuration, health, readiness, docs,
and that every protected operation refuses requests without a valid token
(401, or 503 if the tenant is unreachable; never 2xx). The production image
trusts only the configured tenant's keys, so the protected CRUD lifecycle runs
in the integration suite's test-only harness instead. The smoke is bounded
(per-request and readiness time limits) and creates no records:

```bash
AUTH0_DOMAIN=p2t-ci.invalid AUTH0_AUDIENCE=https://p2t-user-management.ci/api \
  docker compose -p p2t-smoke up --build --detach --wait --wait-timeout 120
scripts/smoke.sh
docker compose -p p2t-smoke down -v
```

GitHub Actions (`.github/workflows/ci.yml`) runs these on every pull request and
every push to `main`. The four jobs cover backend lint, format and unit tests, the
React build and browser suite, PostgreSQL integration, and production-image HTTP smoke. The Docker
jobs always tear their Compose project down, even when a step fails.

Verify a prebuilt image without rebuilding it (revision, platform, non-root
user, then the same smoke check, in a separate `p2t-verify` project whose
database is deleted afterwards):

```bash
scripts/verify-image.sh ghcr.io/jordan-swartz/p2t-user-management@sha256:<digest> <commit SHA> [linux/arm64]
```

The manual **Release** workflow (`.github/workflows/release.yml`, `main` only)
re-runs all of CI on the exact commit, publishes the multi-platform image to
GHCR and runs `verify-image.sh` on the published digest for each platform. On
pull requests that touch image inputs it builds and verifies both platforms
without publishing. See [docs/deployment.md](docs/deployment.md).

## Project layout

```text
backend/
  main.py          app factory and router wiring (uvicorn entry point)
  settings.py      validated environment settings (database, Auth0 domain/audience)
  auth.py          Auth0 access-token verification, JWKS key cache, permission dependencies
  db.py            engine, request-scoped sessions, connectivity check
  models.py        SQLAlchemy model for the users table
  schemas.py       request/response bodies and input validation
  errors.py        domain errors, the JSON error contract, database-outage detection
  middleware.py    request IDs, per-request log line, safe 503/500
  logging_config.py JSON stdout logging with sanitized exceptions
  us_states.py     the 50 accepted U.S. state abbreviations
  routes/ui.py     public SPA settings, root HTML and compiled browser assets
  routes/health.py GET /healthz liveness, GET /readyz database readiness
  routes/users.py  /api/users create, list/filter, get, replace, delete (thin HTTP layer)
  services/user_service.py user operations and transaction boundaries
frontend/          React, Auth0 SDK, Vite and browser tests
migrations/        Alembic environment and revisions (alembic.ini at the root)
docker/            container entrypoint (migrate, then start Uvicorn)
docs/deployment.md release, runtime settings, TLS, migrations and rollback runbook
Dockerfile         locked dependency install + non-root runtime image
compose.yaml       db + api stack, plus db-test + test under the `test` profile
compose.release.yaml override that runs the pinned GHCR image (or P2T_IMAGE) instead of building
scripts/smoke.sh   bounded real-HTTP smoke check of the production image (used by CI)
scripts/verify-image.sh   run a prebuilt image on a fresh database and smoke it
scripts/setup-multiarch-builder.sh   QEMU + BuildKit set-up for the release workflow
postman/           Postman collection with OAuth 2.0 (PKCE) collection auth
tests/
  conftest.py      shared notes on how each suite gets its configuration
  unit/            fast tests with no external services; unit/conftest.py hides
                   your shell's settings variables and .env from every test
  integration/     TestClient + real PostgreSQL (Compose `test` profile):
                   test_users_api.py (create/read, schema, migrations),
                   test_users_crud.py (list/filter/PUT/DELETE, rollback, 500, 503),
                   test_users_auth.py (roles on real data, real-HTTP harness)
  support/tokens.py  test-only in-memory signing keys and token helpers
```
