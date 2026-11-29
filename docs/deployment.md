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
6. After the human gate, pin the verified digest as the default in
   `compose.release.yaml` (and the README) in a delivery-only commit; see
   [Image source commit and delivery commits](#image-source-commit-and-delivery-commits).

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
docker compose -f compose.yaml -f compose.release.yaml up
```

`compose.release.yaml` pins the verified digest and only swaps the API's
`build` for `image`; the database, volume, loopback port, Auth0 reviewer
defaults, health checks and migration-first startup all come from
`compose.yaml`.

### Running a different image (environment variable persistence)

`P2T_IMAGE` overrides the pinned image. A variable set inline
(`P2T_IMAGE=... docker compose ... up`) applies to that one command only;
later `exec`, `logs`, `ps` or `down` commands without it fall back to the
pinned digest, so they would describe a different image. Keep the override
for the whole session instead:

```bash
export P2T_IMAGE=ghcr.io/jordan-swartz/p2t-user-management@sha256:<digest>
# or add the same line (without "export") to the untracked .env file
docker compose -f compose.yaml -f compose.release.yaml up -d
docker compose -f compose.yaml -f compose.release.yaml exec api printenv APP_REVISION
unset P2T_IMAGE   # when done (or remove the .env line)
```

Compose reads `.env` from the project directory on every command, so it is
the durable option; an exported variable lasts only for that shell.

### Compose project isolation

`compose.yaml` sets `name: p2t`, so every command above, from any
directory or clone, uses the **same** Compose project as
`docker compose up --build`: the same container names and the same `pgdata`
volume. Switching between the published image and a source build replaces
the `api` container but keeps the records. A new clone does **not** give a
new database. For an empty, separate database either remove the old one
first (`docker compose down -v`, which deletes its records) or choose another
project name for every command of that session:

```bash
docker compose -p p2t-fresh -f compose.yaml -f compose.release.yaml up -d
docker compose -p p2t-fresh -f compose.yaml -f compose.release.yaml down -v
```

Every project publishes the API on `127.0.0.1:8000`, so only one stack can
run at a time; stop the other one (`docker compose down`) before starting
another, or startup fails with "port is already allocated".

Check what is running:

```bash
docker compose -f compose.yaml -f compose.release.yaml exec api printenv APP_REVISION
docker inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' \
  "$(docker compose -f compose.yaml -f compose.release.yaml ps -q api)"
scripts/verify-image.sh ghcr.io/jordan-swartz/p2t-user-management@sha256:<digest> <commit SHA>
```

`verify-image.sh` uses its own project (`p2t-verify`) with its own volume,
which it deletes when it finishes, so it never reads or changes the `p2t`
records. It still needs port 8000, so stop the `p2t` stack first.

Supported platforms: `linux/amd64` and `linux/arm64` (Apple silicon runs the
arm64 image natively). The arm64 image is built and verified under QEMU
emulation in CI, not on arm64 hardware.

## Image source commit and delivery commits

The published image records the commit it was **built from** (its source
commit) in `APP_REVISION` and the OCI revision label. The current release:

| | |
| --- | --- |
| Image | `ghcr.io/jordan-swartz/p2t-user-management@sha256:0506e6f2db7d53d9b27e4b04110fac5b106623d1603cd8c1a2024eab88188810` |
| Source commit | `712b8452d131efcc0e9ff960af6fc59028b81d5f` (merge of PR #6) |
| Release run | [Release #6](https://github.com/Jordan-Swartz/p2t-user-management/actions/runs/46244315737) |
| Platforms | `linux/amd64`, `linux/arm64` |

The digest can only be known after the release runs, so pinning it is a
later, **delivery-only** commit. It and any later commits that change only
Compose files, docs, CI workflows or tests leave the image unchanged, so
`main` can be ahead of `APP_REVISION` while the pinned image is still exactly
what was verified. The image is rebuilt and re-released only when an image
input changes. To confirm that nothing in the image changed since the source
commit (empty output means the image is current):

```bash
git diff --stat 712b8452d131efcc0e9ff960af6fc59028b81d5f HEAD -- \
  Dockerfile .dockerignore pyproject.toml uv.lock .python-version alembic.ini \
  backend migrations docker frontend/package.json frontend/package-lock.json \
  frontend/index.html frontend/src frontend/public
```

If that lists changes, run the Release workflow again and pin the new digest.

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

Each container runs `alembic upgrade head` at startup. An older image only
knows the migrations it shipped with, so if a newer release has already
applied a migration the older image does not contain, the older container
**fails at startup** (Alembic cannot locate the database's current revision)
even when the schema change itself was additive. Migrations are never
downgraded automatically.

1. Pick the previous digest from an earlier Release run summary.
2. Compare the database's revision with the older image's head:

   ```bash
   # current database revision (run in the running, newer container)
   docker compose -f compose.yaml -f compose.release.yaml exec api alembic current
   # newest revision the older image knows
   docker run --rm --entrypoint alembic <older image@digest> heads
   ```

3. Same revision, or the database is at one of the older image's revisions:
   redeploy the older digest directly.
4. Database is ahead of the older image: either restore the pre-release
   backup, or, while the **newer** image is still running, downgrade to the
   older head first (`alembic downgrade <older head>`). A downgrade can drop
   data (for example, `0001` drops the `users` table), so read the
   migration's `downgrade()` and back up before running it.
5. Redeploy with `P2T_IMAGE` (exported or in `.env`, see above) or the
   platform's image setting set to that digest, then check `/readyz`,
   `APP_REVISION` and a signed-in request.

Currently there is one migration (`0001_create_users_table`), so every
released image so far shares the same schema head.

## Limitations

- No live hosting is provisioned; the Compose stack publishes on loopback only.
- Base images (`python:3.12-slim`, `node:24-bookworm-slim`, `postgres:17`)
  and the BuildKit builder image are referenced by tag, so a rebuild of the
  same commit can produce a different digest. The published digest is what
  was verified.
- Images carry no SBOM or provenance attestation.
