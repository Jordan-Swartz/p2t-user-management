# P2T — User Management

A containerized user management application providing a REST API and web interface for creating, viewing, updating, deleting, and filtering user records.

## How It Works

Docker Compose runs two containers: a FastAPI backend serving the React interface and a PostgreSQL database with persistent storage. Auth0 provides authentication through OAuth 2.0 with PKCE, while the backend verifies access tokens and enforces role-based permissions.

**Technology Stack**

| Component      | Technology                                  |
| -------------- | ------------------------------------------- |
| Backend        | Python 3.12, FastAPI, Uvicorn               |
| Frontend       | React, Vite                                 |
| Database       | PostgreSQL 17, SQLAlchemy, Alembic, Psycopg |
| Authentication | Auth0, OAuth 2.0, OIDC, JWT, RBAC           |
| Testing        | Pytest, Playwright                          |
| Deployment     | Docker, GitHub Actions, GHCR                |
| Code Quality   | Ruff, Prettier                              |

## Prerequisites

- Git
- Docker with Docker Compose
- Internet access for image downloads and Auth0 authentication
- Reviewer credentials (provided privately)
- Postman or cURL for direct API testing

Python and Node.js are not required to run the containerized application.

## How to Run

### 1. Clone the Repository

```bash
git clone https://github.com/Jordan-Swartz/p2t-user-management.git
cd p2t-user-management
```

### 2. Run the Application

**Option A — Run the Published Docker Image (Recommended)**

Downloads the verified application image from GitHub Container Registry without building locally. Supports AMD64 and ARM64.

```bash
docker compose -f compose.yaml -f compose.release.yaml up
```

**Option B — Build From Source**

Builds the application image locally from the repository's source code and starts the application and PostgreSQL containers.

```bash
docker compose up --build
```

Both options start the API and database containers, apply database migrations, and serve the application on port 8000. Application logs are displayed directly in the terminal. Run only one option at a time.

### 3. Access the Application

| Resource                  | URL                                                                      |
| ------------------------- | ------------------------------------------------------------------------ |
| Web Interface             | [http://127.0.0.1:8000](http://127.0.0.1:8000)                           |
| Swagger API Documentation | [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)                 |
| OpenAPI Specification     | [http://127.0.0.1:8000/openapi.json](http://127.0.0.1:8000/openapi.json) |
| Health Check              | [http://127.0.0.1:8000/healthz](http://127.0.0.1:8000/healthz)           |
| Database Readiness        | [http://127.0.0.1:8000/readyz](http://127.0.0.1:8000/readyz)             |

Select **Sign in** on the web interface and use the provided reviewer credentials.

### 4. Stop the Application

Press `Ctrl+C` in the running terminal to stop the application, then run one of the following commands.

**Preserve Database Records**

Removes the containers while preserving database records across restarts.

```bash
docker compose down
```

**Delete Database Records**

Removes the containers and permanently deletes stored database records.

```bash
docker compose down -v
```

## REST API

The API manages user records containing a unique ID, full name, integer age, and U.S. birth state.

### Endpoints

| Method | Endpoint                    | Description        | Success |
| ------ | --------------------------- | ------------------ | ------- |
| POST   | `/api/users`                | Create user        | 201     |
| GET    | `/api/users`                | List users         | 200     |
| GET    | `/api/users?birth_state=CA` | Filter users       | 200     |
| GET    | `/api/users/{id}`           | Retrieve user      | 200     |
| PUT    | `/api/users/{id}`           | Replace user       | 200     |
| DELETE | `/api/users/{id}`           | Delete user        | 204     |
| GET    | `/healthz`                  | Application health | 200     |
| GET    | `/readyz`                   | Database readiness | 200     |

### Example Request Body

```json
{
  "name": "Jordan Swartz",
  "age": 23,
  "birth_state": "CA"
}
```

Names must contain 1–120 characters, age must be an integer between 0 and 130, and birth state must be a valid U.S. state abbreviation. POST and PUT require all three fields.

### Error Responses

| Status | Description                     |
| ------ | ------------------------------- |
| 401    | Missing or invalid access token |
| 403    | Insufficient permissions        |
| 404    | User not found                  |
| 422    | Invalid input                   |
| 500    | Unexpected server error         |
| 503    | Service temporarily unavailable |

## Direct API Testing

To test only the backend, start the published Docker image using the instructions above and interact directly with the API. Opening the web interface is not required.

### Postman (Recommended)

1. Import `postman/user-management.postman_collection.json`.
2. Open the collection's **Authorization** tab.
3. Select **Get New Access Token**.
4. Sign in using the provided reviewer credentials.
5. Select **Use Token** and execute the requests.

OAuth 2.0 with PKCE is preconfigured in the collection.

The collection's CRUD walkthrough is designed for the Administrator role. Creating a user automatically saves its ID for subsequent requests.

For Viewer testing, use an existing user ID. Read operations should return 200, and write operations should return 403. Saved Administrator assertions may report failed tests when Viewer writes are correctly rejected.

### cURL

Obtain an access token using Postman and store it privately in your terminal:

```bash
read -rs ACCESS_TOKEN && export ACCESS_TOKEN
```

Paste the access token and press Enter. Run the following examples in Bash or Zsh:

```bash
API=http://127.0.0.1:8000/api/users
AUTH=(-H "Authorization: Bearer $ACCESS_TOKEN")

# Create user
curl -i "${AUTH[@]}" -X POST "$API" \
  -H 'Content-Type: application/json' \
  -d '{"name":"Jordan Swartz","age":23,"birth_state":"CA"}'

# List users
curl -i "${AUTH[@]}" "$API"

# Filter users
curl -i "${AUTH[@]}" "$API?birth_state=CA"
```

Set `ID` to the ID returned by the create request:

```bash
ID=1  # Replace with the actual returned ID

# Retrieve user
curl -i "${AUTH[@]}" "$API/$ID"

# Update user
curl -i "${AUTH[@]}" -X PUT "$API/$ID" \
  -H 'Content-Type: application/json' \
  -d '{"name":"Jordan Swartz","age":24,"birth_state":"CA"}'

# Delete user
curl -i "${AUTH[@]}" -X DELETE "$API/$ID"

# Verify missing user (404)
curl -i "${AUTH[@]}" "$API/$ID"

# Verify authentication is required (401)
curl -i "$API"

unset ACCESS_TOKEN AUTH
```

The full CRUD sequence requires an Administrator access token. Never commit or share access tokens.

## Browser Interface & Authentication

The React interface provides a user directory with birth-state filtering and role-based controls.

| Capability   | Administrator | Viewer |
| ------------ | ------------- | ------ |
| View users   | Yes           | Yes    |
| Filter users | Yes           | Yes    |
| Create users | Yes           | No     |
| Update users | Yes           | No     |
| Delete users | Yes           | No     |

Auth0 handles sign-in through Universal Login. The frontend sends bearer access tokens to the API, where FastAPI verifies token signatures, claims, and permissions independently of the UI.

Public Auth0 configuration is supplied automatically by Docker Compose. No manual tenant configuration is required for reviewers.

## Tests & Verification

### Integration Tests

Run repeatable integration tests against an isolated PostgreSQL database:

```bash
docker compose -p p2t-test --profile test run --build --rm test
docker compose -p p2t-test --profile test down -v
```

These tests cover CRUD, filtering, validation, missing records, authentication, permissions, and database failures. They do not modify the application's database or require live Auth0 credentials.

### Backend Unit Tests & Code Quality

Requires [uv](https://docs.astral.sh/uv/) 0.11+.

```bash
uv sync --locked
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest -m 'not integration'
```

### Frontend Tests

Requires Node.js 22.12 or newer.

```bash
cd frontend
npm ci
npm run format:check
npm test
npm run build
npx playwright install chromium
npm run test:browser
cd ..
```

### Validation Results

| Test Suite                   | Tests Passed |
| ---------------------------- | -----------: |
| Backend unit tests           |          260 |
| PostgreSQL integration tests |           77 |
| Frontend unit tests          |            4 |
| Browser tests                |           10 |
| **Total**                    |      **351** |

GitHub Actions runs automated code-quality checks, tests, builds, and HTTP smoke checks. The release workflow additionally verifies the published image on both supported architectures.

### Application Logging

```bash
docker compose logs -f api
```

The backend provides structured JSON logs, request correlation IDs, HTTP status codes, request durations, and sanitized exception diagnostics.

For release verification, smoke testing, deployment, and rollback instructions, see [Deployment Runbook](docs/deployment.md). Stop the reviewer stack before running isolated image smoke checks to avoid a port conflict on port 8000.

## AI-Assisted Development

This project followed a human-led, AI-assisted software engineering process that deliberately combined **AI augmentation** and **agentic development**. I retained ownership of requirements, architecture, system design, implementation strategy, technical decisions, testing, and final validation throughout the development lifecycle.

### AI Augmentation — Engineering Partnership

- **OpenAI GPT-6.2 Sol (Medium):** Used as an engineering partner to evaluate requirements, explore architectural decisions and trade-offs, refine the technology stack, develop a phased implementation plan, and establish measurable success criteria through human-led facilitation.
- **OpenAI GPT-6.2:** Used throughout development phases as a secondary technical reasoning and review partner to evaluate specific implementation details, investigate potential issues, and refine nuances and engineering decisions.

### AI Agency — Controlled Implementation

- **Claude Code — Opus 5.5 (Medium):** Used for controlled agentic development through a structured, phased implementation plan. Each phase was governed by build prompts, architectural constraints, and explicit acceptance criteria, with subagents delegated specific implementation responsibilities. A persistent `CLAUDE.md` established my engineering standards for modularity, encapsulation, separation of concerns, code readability, documentation, testing, security, and Git practices. Development followed an incremental build → test → verify → commit → push workflow. At the end of each phase, I then personally reviewed the code, evaluated technical decisions, conducted additional testing, and approved and merged the pull request before authorizing the next phase.
- **Codex — Astra 6.2 (High):** Used for frontend implementation based on my [Figma design](https://www.figma.com/design/YZISh3ZCU8QnhUoGCzhPP8/P2T---User-Management-UI?node-id=0-1&t=IvTs8m5TiB9shNWg-1), detailed build prompt, functional requirements, and established backend architecture.

Agentic development was deliberately constrained to defined implementation phases rather than unrestricted end-to-end execution.

### Human Oversight & Independent Validation

Following each implementation phase, I personally reviewed the code and key architectural components, evaluated readability, modularity, encapsulation, and separation of concerns, and performed functional verification before approving and merging pull requests.

A separate **OpenAI Astra 6.2 (High)** session was used to conduct an independent codebase audit and security review against the original requirements, engineering design, and success criteria.

Validation included:

- Automated unit and integration testing and CI/CD verification.
- Live Administrator and Viewer authentication and authorization testing.
- Browser-based CRUD operations and filtering.
- Authenticated API requests through Postman.
- Database persistence and Docker startup verification.
- Published release image verification.
- Repository and container image secrets checks.

### Engineering Ownership & Documentation

I authored a comprehensive engineering playbook documenting the system architecture, implementation decisions, technical trade-offs, testing methodology, and operational workflows.

The purpose of the playbook is to make every major component of the project accessible, understandable, and independently verifiable through a consistent four-part structure:

- **What Was Built & Why** — Implementation scope, engineering rationale, and design decisions.
- **How It Works** — Architecture, component responsibilities, and execution flows.
- **Running & Verification** — Operational instructions, testing procedures, and validation.
- **Key Points** — Important technical considerations, trade-offs, and limitations.

The guiding principle throughout this project was to leverage AI to accelerate implementation and augment engineering judgment without delegating technical accountability. AI-generated contributions remained subject to structured review, evidence-based testing, and human approval.

## Project Limitations

- Designed for local evaluation using synthetic user records.
- Authentication depends on Auth0 availability.
- Pagination and user-selectable sorting are not implemented.
- No hosted cloud deployment or centralized monitoring is provisioned.
- The published image is pinned by digest; rebuilding from mutable base-image tags may produce a different digest.
- Production deployment requires dedicated database credentials, HTTPS, and appropriate infrastructure configuration.

## Project Layout

```text
p2t-user-management/
├── backend/
│   ├── routes/             REST API, health, UI serving
│   ├── services/           Business logic and transactions
│   ├── auth.py             Token and permission verification
│   ├── db.py               Database connections and sessions
│   ├── models.py           Database models
│   ├── schemas.py          Input and response validation
│   ├── middleware.py       Request context and errors
│   ├── logging_config.py   Structured logging
│   ├── errors.py           Exception handling
│   ├── us_states.py        State abbreviations
│   ├── settings.py         Runtime configuration
│   └── main.py             Application factory
├── frontend/               React UI and browser tests
├── migrations/             Alembic database migrations
├── tests/                  Backend unit and integration tests
├── postman/                API testing collection
├── scripts/                Image verification and smoke checks
├── docker/                 Container entrypoint
├── docs/                   Deployment runbook
├── .github/workflows/      CI and release automation
├── .env.example            Environment configuration template
├── Dockerfile              Application image definition
├── compose.yaml            Container and test configuration
├── compose.release.yaml    Published image configuration
├── pyproject.toml          Python project configuration
├── uv.lock                 Locked Python dependencies
└── README.md
```
