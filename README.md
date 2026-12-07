# AI Business Operations Manager

[![CI](https://github.com/mharoonkhan326-ship-it/ai-business-operations/actions/workflows/ci.yml/badge.svg)](https://github.com/mharoonkhan326-ship-it/ai-business-operations/actions/workflows/ci.yml)

Local prototype of a multi-tenant operations desk. A business keeps its catalog, customers, orders, and channel connections in one place. The assistant answers from stored prices, stock, and delivery rules.

This is a controlled local build. It is not a production launch, a Meta-approved app, or a payment-taking product.

## Screenshots

### Overview

![Operations overview](docs/screenshots/overview.png)

### Catalog and customers

![Customers in light mode](docs/screenshots/customers-light.png)

![Customers in dark mode](docs/screenshots/customers-dark.png)

![Products](docs/screenshots/products.png)

![Orders](docs/screenshots/orders.png)

### Inbox and channels

![Unified inbox](docs/screenshots/inbox.png)

![Integrations](docs/screenshots/integrations.png)

### Assistant settings

![AI settings](docs/screenshots/ai-settings.png)

![Languages and voice](docs/screenshots/languages.png)

![Dashboard test chat](docs/screenshots/test-chat.png)

### Local stack

![Docker compose services](docs/screenshots/docker.png)

## What you need

- Docker Desktop
- Python 3.12, for tests on the host
- Node.js 22, for the dashboard on the host

## Setup

1. Copy `.env.example` to `.env`.
2. Replace every `change-me` value. `SECRET_KEY` must be at least 32 characters.
3. Generate `CREDENTIALS_KEY` before saving a live channel token:

```powershell
python -c "import base64,secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
```

4. For host-side Next.js, copy `frontend/.env.example` to `frontend/.env.local`.

## Run

Start PostgreSQL and Redis first, then the API:

```powershell
docker compose up -d postgres redis
```

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\alembic upgrade head
.\.venv\Scripts\uvicorn app.main:app --reload --port 8000
```

Dashboard:

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:3000`. Register, create a business, then add products.

The full stack, including the worker and the local proxy on port 8080, is:

```powershell
docker compose up --build
```

When the frontend is built for Compose, `NEXT_PUBLIC_API_URL` is empty so the browser calls `/api` on the same origin. Caddy on port 8080 forwards `/api` to the backend.

## Tests

PostgreSQL and Redis must be running. Tests use `TEST_DATABASE_URL` and truncate that database.

```powershell
cd backend
.\.venv\Scripts\python -m pytest
```

## Configuration

See `.env.example`. Do not commit `.env`.

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | Application role. This role is not a superuser, so row-level security applies. |
| `DATABASE_ADMIN_URL` | Migrations and tests only. |
| `AI_PROVIDER` | `auto` uses OpenAI when `OPENAI_API_KEY` is set, otherwise the labeled mock provider. |
| `META_APP_SECRET` / `META_VERIFY_TOKEN` | Required before live WhatsApp or Instagram webhooks. |
| `BILLING_WEBHOOK_SECRET` | Required before a billing webhook is accepted. |
| `ALLOW_UNPAID_PLAN_CHANGES` | Local only. Lets a manager switch plans without a payment. |

## API

Interactive docs are at `http://localhost:8000/docs` when `APP_ENV` is not `production`.

Main groups:

- `POST /api/auth/register`, `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/me`
- `POST /api/businesses`, `GET /api/business`, `PATCH /api/business`
- `/api/products`, `/api/customers`, `/api/orders`
- `GET /api/dashboard`, `/api/notifications`
- `/api/integrations`, `/api/ai/simulate`
- `GET/POST /api/webhooks/whatsapp` and `/api/webhooks/instagram`
- `/api/billing`

Money is stored in minor units (paisa for PKR). The browser never sends `tenant_id`. The session cookie and `X-Business-Id` choose the business.

## GitHub checks

Every push runs [`.github/workflows/ci.yml`](.github/workflows/ci.yml). That file is CI: GitHub starts Postgres and Redis, then runs the API tests. A green check means this commit still passes. Backup tests stay on this computer because they talk to the local Docker engine.

## Live demo

[`render.yaml`](render.yaml) is the CD description. After CI passes, Render can publish the dashboard and the API. See the Render section in `DEPLOYMENT.md`. Worker and scheduler are described there too. Render charges for those two, so they are not turned on in the free blueprint.

## Status

See `PROJECT_STATUS.md`. Architecture is in `ARCHITECTURE.md`. Security notes are in `SECURITY.md`.
