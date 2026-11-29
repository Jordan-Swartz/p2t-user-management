# Deployment runbook

How the API image is released, how to run a released image, and what a real
deployment must provide. No cloud environment is provisioned by this project;
these are the steps and settings an operator applies on their own platform.

## Release

1. Merge to `main` with CI green.
2. **Actions > Release > Run workflow**, branch `main`. Other branches are
   refused by the first job.
3. The workflow re-runs every CI job (`ci.yml`) on that exact commit. Only if
   all pass does `publish` build `linux/amd64` and `linux/arm64` and push
   `ghcr.io/jordan-swartz/p2t-user-management:sha-<full commit SHA>`.
4. `verify-published` pulls the pushed digest once per platform (no rebuild)
   and runs `scripts/verify-image.sh`: revision, platform, non-root user,
   health, readiness, UI, public config, and 401 on every protected route.
5. The run summary lists the commit, tag, **digest** and platforms, and the
   command to run that digest. Always deploy by digest
   (`...@sha256:<digest>`); tags are labels, digests are the identity.

Only `publish` holds `packages: write`, using the run's short-lived
`GITHUB_TOKEN`. There is no `latest` tag.

### One-time GitHub setting: public package

GHCR creates new user packages as **private**. For anonymous pulls, after the
first release: GitHub profile > **Packages** > `p2t-user-management` >
**Package settings** > **Change visibility** > **Public**. Also confirm under
**Manage Actions access** that the `p2t-user-management` repository has
**Write** (GitHub adds it automatically when the workflow creates the package).
GitHub does not let a public package be made private again, so make it
public only when the image is ready to share.

## Run a released image

From a checkout of the repository (the image is pulled, never rebuilt):

```bash
P2T_IMAGE=ghcr.io/jordan-swartz/p2t-user-management@sha256:<digest> \
  docker compose -f compose.yaml -f compose.release.yaml up
```

`compose.release.yaml` only swaps the API's `build` for `image`; the database,
volume, loopback port, Auth0 reviewer defaults, health checks and
migration-first startup all come from `compose.yaml`.

Check what is running:

```bash
docker compose -f compose.yaml -f compose.release.yaml exec api printenv APP_REVISION
docker inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' \
  "$(docker compose -f compose.yaml -f compose.release.yaml ps -q api)"
scripts/verify-image.sh ghcr.io/jordan-swartz/p2t-user-management@sha256:<digest> <commit SHA>
```

`verify-image.sh` uses its own Compose project (`p2t-verify`) and deletes its
database volume when it finishes; it does not touch the reviewer stack.

Supported platforms: `linux/amd64` and `linux/arm64` (Apple silicon runs the
arm64 image natively). The arm64 image is built and verified under QEMU
emulation in CI, not on arm64 hardware.

## Runtime configuration

| Variable | Secret? | Notes |
| -------- | ------- | ----- |
| `DATABASE_URL` | **yes** | `postgresql+psycopg://user:password@host:5432/db`. Inject from the platform's secret store; never bake it into an image or commit it. |
| `AUTH0_DOMAIN` | no | Tenant host name only. The issuer and JWKS URL are derived from it (always HTTPS). |
| `AUTH0_AUDIENCE` | no | Identifier of the Auth0 API. |
| `AUTH0_SPA_CLIENT_ID` | no | Public SPA client (PKCE, no client secret). Served to the browser by `/ui-config.json`. |
| `PORT` | no | Port Uvicorn listens on inside the container (default `8000`). If you change it, change the platform's health check port too (Compose's probes use 8000). |
| `APP_NAME` | no | Title in the OpenAPI docs. |

Auth0 settings are read at **runtime**, never compiled into the image, so the
same digest works against another tenant by changing these variables. Missing
or invalid values stop the container at startup: the image always requires
authentication and has no bypass. `APP_REVISION` is set by the image build;
do not override it.

## Auth0 for a hosted origin

For each origin the UI is served from (for example `https://users.example.com`),
in the Auth0 SPA application settings add exactly that origin, without a path,
to **Allowed Callback URLs**, **Allowed Logout URLs** and **Allowed Web
Origins**. The UI uses `window.location.origin` for its callback and logout
return. Hosted origins must use HTTPS; plain HTTP is registered only for
`http://localhost:8000` and `http://127.0.0.1:8000`. The Postman client keeps
its own callback (`https://oauth.pstmn.io/v1/callback`).

## Database

- Use a private PostgreSQL 17 instance reachable only from the API's network;
  do not publish its port. Use TLS to the database when it leaves the host
  (add `?sslmode=require` or stricter to `DATABASE_URL`).
- Use a dedicated role that owns the schema (migrations create and alter the
  `users` table). Back up before releasing a version with new migrations.

## Startup, migrations and readiness

- Each container runs `alembic upgrade head` before Uvicorn starts and exits
  non-zero if a migration fails, so it never serves an unmigrated schema.
- Run **one instance** while migrating. Concurrent first starts could race on
  the same migration. To scale out, run the migration once (a one-off
  container with the same image and `alembic upgrade head`), then start
  replicas.
- Liveness: `GET /healthz` (process only). Readiness: `GET /readyz` (bounded
  database check; `503` while the database is unreachable). Route traffic
  only to ready instances; do not restart an instance just because `/readyz`
  fails.

## TLS termination

Terminate HTTPS at a reverse proxy or load balancer and forward plain HTTP to
the container's `PORT`. The UI and API use only relative, same-origin paths
(`/api/users`, `Location: /api/users/{id}`), so no base-URL setting is needed.
Do not expose the container's HTTP port directly to the internet. Keep the UI
and API on one origin; the app deliberately sends no CORS headers.

## Rollback

1. Pick the previous digest from an earlier Release run summary.
2. Confirm that its migrations are a prefix of the current database's
   (`alembic current` in the running container, compared with the older
   image's `migrations/versions`). If the newer release added migrations,
   either the older code still works with the newer schema (additive change)
   or the database must be restored from the pre-release backup first.
   Migrations are not downgraded automatically.
3. Redeploy with `P2T_IMAGE` (or the platform's image setting) set to that
   digest and check `/readyz`, `APP_REVISION` and a signed-in request.

## Limitations

- No live hosting is provisioned; the Compose stack publishes on loopback only.
- Base images (`python:3.12-slim`, `node:24-bookworm-slim`, `postgres:17`)
  and the BuildKit builder image are referenced by tag, so a rebuild of the
  same commit can produce a different digest. The published digest is what
  was verified.
- Images carry no SBOM or provenance attestation.
