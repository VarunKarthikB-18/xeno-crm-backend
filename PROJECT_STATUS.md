# Xeno CRM Backend — Project Status Report

**Generated:** 2026-06-13  
**Stack:** FastAPI · SQLAlchemy 2.0 (async) · MySQL · Gemini API · Python 3.11+

---

## 1. Current Architecture

```
┌─────────────────────────────────────────────────────────┐
│                     CLIENT / FRONTEND                    │
│                  (React/Next.js — not built)             │
└──────────────────────────┬──────────────────────────────┘
                           │ HTTP (Bearer JWT)
                           ▼
┌─────────────────────────────────────────────────────────┐
│               CRM BACKEND  (port 8000)                  │
│                     app/main.py                         │
│                                                         │
│  Routers                                                │
│  ├── /auth          JWT login + me                      │
│  ├── /segments      CRUD + preview (rule engine)        │
│  ├── /campaigns     CRUD + launch + receipts + logs     │
│  └── /agent         Gemini AI multi-turn conversations  │
│                                                         │
│  Services / Repos                                       │
│  ├── rule_engine    RuleGroup → SQL WHERE (MySQL)        │
│  ├── seg_repo       Segment CRUD + audience preview     │
│  ├── camp_repo      Campaign CRUD + state transitions   │
│  ├── log_repo       Bulk insert + receipt + counters    │
│  └── svc.campaign   Launch orchestration + dispatch     │
│                                                         │
│  Agent Layer                                            │
│  ├── runner.py      Gemini API loop + history           │
│  ├── executor.py    Tool→repo bridge                    │
│  └── definitions.py 5 FunctionDeclarations             │
└──────────┬──────────────────────────┬───────────────────┘
           │ aiomysql (async)          │ HTTP POST /dispatch
           ▼                           ▼
┌─────────────────┐       ┌──────────────────────────────┐
│   MySQL 8.0+    │       │  CHANNEL SERVICE (port 8001) │
│                 │       │   channel_service/main.py    │
│  7 tables       │       │                              │
│  (see §2)       │       │  Simulates delivery:         │
└─────────────────┘       │  sent → delivered → opened   │
                          │        → read → clicked       │
                          │  (or sent → failed at 10%)    │
                          │                              │
                          │  Callbacks:                  │
                          │  POST /campaigns/receipts    │
                          └──────────────────────────────┘
```

### Database Schema (7 tables)

| Table | Primary Key | Key Columns |
|---|---|---|
| `users` | UUID string | email (unique), name, password_hash, picture |
| `customers` | UUID string | email (unique), name, city, total_spend, visit_count, last_order_at |
| `orders` | UUID string | customer_id (FK→customers CASCADE), amount, items (JSON), channel |
| `segments` | UUID string | name, conditions (JSON RuleGroup), preview_count, created_by (FK→users) |
| `campaigns` | UUID string | segment_id (FK), message_template, channel, status, total_count, sent/delivered/failed/opened/read/clicked_count, launched_at |
| `communication_logs` | UUID string | campaign_id (FK), customer_id (FK), status, sent/delivered/opened/read/clicked_at |
| `ai_conversations` | UUID string | user_id (FK), title, messages (JSON), updated_at |

**All PKs are UUID v4 strings (36 chars). No auto-increment integers.**

---

## 2. Completed Modules

### Phase 1 — Data Layer
- [x] **SQLAlchemy 2.0 async models** — all 7 tables with typed `Mapped[]` columns
- [x] **Alembic migration** — `001_initial_schema.py` covers full schema including all ENUMs and indexes
- [x] **Faker seed script** (`scripts/seed.py`) — 200 customers, 1–7 orders each, 4 segments, 4 campaigns (2 completed, 1 running, 1 draft), 2 demo users

### Phase 2 — Rule Engine + Segments
- [x] **Rule Engine** (`app/lib/rule_engine.py`)
  - Recursive `RuleGroup` / `Condition` Pydantic v2 model with `model_rebuild()`
  - `build_filter()` → SQLAlchemy WHERE clause (MySQL-specific `DATEDIFF`)
  - `evaluate()` → pure-Python evaluator (no DB; used in tests and seed script)
  - NULL semantics: `last_order_at = NULL` matches `>=` and `>` operators (infinite days); excluded from `<=` and `<`
- [x] **Segment CRUD** — `POST/GET/PATCH/DELETE /segments`
- [x] **Segment preview** — `POST /segments/preview` (unsaved conditions) + `GET /segments/{id}/preview` (saved)
- [x] **JWT Auth** — PBKDF2-SHA256 password hashing (260K iterations), HS256 JWT, `GET /auth/me`

### Phase 3 — Campaign Execution
- [x] **Campaign CRUD** — `POST/GET/PATCH/DELETE /campaigns` (PATCH/DELETE only on DRAFT)
- [x] **Campaign launch** — `POST /campaigns/{id}/launch` → DRAFT → RUNNING → COMPLETED (background)
- [x] **Communication log bulk insert** — SQLAlchemy Core `insert()`, one row per customer
- [x] **Receipt callback endpoint** — `POST /campaigns/receipts` (no auth, idempotent, always HTTP 200)
- [x] **Atomic counter updates** — `UPDATE campaigns SET col = col + 1` (no load-then-save race)
- [x] **State machine validation** — `COMM_STATUS_TRANSITIONS` dict governs all status changes
- [x] **Channel Service** (`channel_service/`) — separate FastAPI app, simulates delivery with configurable rates and delays

### Phase 4 — AI Agent Layer
- [x] **5 Gemini tools** — `preview_segment`, `create_segment`, `draft_campaign`, `launch_campaign`, `get_campaign_stats`
- [x] **Multi-turn conversation loop** — history stored in `ai_conversations.messages` as Gemini Content JSON
- [x] **Approval gate** — system prompt enforces preview → create → draft → ask → launch sequence; `launch_campaign` never called without explicit user YES
- [x] **Conversation persistence** — `POST /agent/conversations`, `POST /agent/conversations/{id}/message`, `GET` endpoints
- [x] **Business logic preserved** — executor calls the same repos/services as the HTTP routers; no validation bypassed

### Tests
- [x] `tests/test_rule_engine.py` — **73 tests**, pure Python, no DB required
- [x] `tests/test_campaign_lifecycle.py` — **78 tests**, pure Python, no DB required
- [x] `tests/test_e2e_campaign.py` — **1 integration test**, requires live MySQL; skipped automatically if DB unavailable
  - 100-customer campaign, deterministic delivery simulation, verifies campaign counters == SQL aggregation
- [x] `pytest.ini` — `asyncio_mode = auto`, `testpaths = tests`, `pythonpath = .`

---

## 3. Pending Modules

| Module | Notes |
|---|---|
| **Customer ingestion API** | No `POST /customers` or `POST /customers/bulk` route exists. Currently customers are created only by the seed script. |
| **Order ingestion API** | No `POST /orders` route. Orders exist in the DB (via seed) but there is no live ingest endpoint to update `total_spend`, `visit_count`, `last_order_at` atomically. |
| **List endpoint filtering/sorting** | All `GET` list endpoints accept only `skip` and `limit`. No status filter, date range, or search. |
| **Rate limiting** | No request throttling on any endpoint. |
| **Webhook auth for receipts** | `POST /campaigns/receipts` has no shared-secret verification. Any caller can post fake delivery events. |
| **Production auth (OAuth/SSO)** | Current auth is a demo PBKDF2 system. Google OAuth / SAML / OIDC not implemented. |
| **Large-campaign job queue** | Dispatch runs as a FastAPI `BackgroundTask`. For campaigns > ~10K customers a proper queue (Celery, ARQ, or Cloud Tasks) is needed to avoid memory pressure and request timeouts. |
| **Frontend** | Entire frontend is unbuilt (see §9). |
| **Analytics / reporting** | No aggregation endpoints (e.g., campaign performance over time, customer cohort reports). |
| **Deployment config** | No Dockerfile, docker-compose, CI pipeline, or infrastructure-as-code (see §10). |
| **Soft deletes** | Deleting a segment with associated campaigns, or a campaign with logs, will fail with a FK constraint. No cascade soft-delete strategy. |

---

## 4. Environment Variables

Both services read from a single `.env` file in the project root.

### CRM Backend (`app/config.py`)

| Variable | Default | Required | Notes |
|---|---|---|---|
| `DATABASE_HOST` | `localhost` | | MySQL host |
| `DATABASE_PORT` | `3306` | | MySQL port |
| `DATABASE_NAME` | `xeno_crm` | | Must exist before migration |
| `DATABASE_USER` | `root` | | |
| `DATABASE_PASSWORD` | _(empty)_ | **Yes** | |
| `JWT_SECRET` | `change-me-in-production` | **Yes** | Change before any real deployment |
| `JWT_ALGORITHM` | `HS256` | | |
| `JWT_EXPIRE_HOURS` | `24` | | |
| `GEMINI_API_KEY` | _(empty)_ | **Yes** (for AI) | Google AI Studio key; agent returns 503 if missing |
| `GEMINI_MODEL` | `gemini-2.0-flash` | | Any Gemini model that supports function calling |
| `CHANNEL_SERVICE_URL` | `http://localhost:8001` | | Where the CRM sends dispatch requests |
| `CRM_BASE_URL` | `http://localhost:8000` | | Where the channel service sends receipt callbacks |

### Channel Service (`channel_service/config.py`)

All variables below are optional (defaults shown are what the seed data was built against):

| Variable | Default | Notes |
|---|---|---|
| `CRM_BASE_URL` | `http://localhost:8000` | Receipt callback target |
| `DELIVERY_SUCCESS_RATE` | `0.90` | Fraction of messages that reach the recipient |
| `OPEN_RATE` | `0.60` | Fraction of delivered that are opened |
| `READ_RATE` | `0.50` | Fraction of opened that are read |
| `CLICK_RATE` | `0.20` | Fraction of read that are clicked |
| `SEND_DELAY_MIN/MAX` | `0.3 / 1.5` s | Simulated send latency range |
| `DELIVER_DELAY_MIN/MAX` | `0.5 / 2.0` s | Simulated delivery latency range |
| `ENGAGE_DELAY_MIN/MAX` | `1.0 / 5.0` s | Simulated engagement latency range |

### Minimal `.env` for local development

```dotenv
DATABASE_PASSWORD=your_mysql_password
JWT_SECRET=replace-with-a-long-random-string
GEMINI_API_KEY=AIza...your_key_here
```

---

## 5. How to Run the Backend Locally

```bash
# 1. Clone and enter the project
cd xeno-crm-backend

# 2. Create and activate a virtual environment
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS/Linux:
source .venv/bin/activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Create the .env file (see §4 for full list)
cp .env.example .env          # if .env.example exists, otherwise create manually
# Edit DATABASE_PASSWORD, JWT_SECRET, GEMINI_API_KEY

# 5. Create the MySQL database
mysql -u root -p -e "CREATE DATABASE xeno_crm CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"

# 6. Run Alembic migrations
alembic upgrade head

# 7. (Optional) Seed demo data — 2 users, 200 customers, 4 segments, 4 campaigns
python -m scripts.seed
# Seed users: alice@xenocrm.demo / demo1234   bob@xenocrm.demo / demo1234

# 8. Start the CRM backend
uvicorn app.main:app --reload --port 8000

# API docs available at:
#   http://localhost:8000/docs    (Swagger UI)
#   http://localhost:8000/redoc   (ReDoc)
```

### Install dev dependencies (to run tests)

```bash
pip install -r requirements-dev.txt

# Run all pure-Python tests (no DB needed)
pytest tests/test_rule_engine.py tests/test_campaign_lifecycle.py -v

# Run the E2E integration test (requires live MySQL)
pytest tests/test_e2e_campaign.py -v -s

# Run everything (E2E auto-skipped if DB unavailable)
pytest -v
```

---

## 6. How to Run the Channel Service Locally

The channel service is a **separate FastAPI process**. It must be running for campaign dispatch to send real simulated delivery callbacks.

```bash
# In a second terminal (same venv, same .env)
uvicorn channel_service.main:app --reload --port 8001

# Health check
curl http://localhost:8001/health
# {"status":"ok","service":"channel-service"}
```

**Call flow once both services are running:**

```
POST /campaigns/{id}/launch
  → svc.launch()        (CRM: sets RUNNING, computes audience)
  → dispatch_campaign() (CRM background task)
      → POST http://localhost:8001/dispatch  (one per customer)
          → simulate_delivery()             (channel service background task)
              → POST http://localhost:8000/campaigns/receipts  (callback per status event)
                  → atomic counter increment on campaigns table
```

---

## 7. API Endpoint Inventory

### Authentication

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/auth/login` | None | Email + password → Bearer JWT |
| `GET` | `/auth/me` | Bearer | Returns `{id, name, email}` for current user |

### Segments

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/segments/preview` | Bearer | Preview audience count + 10 samples for unsaved conditions |
| `POST` | `/segments` | Bearer | Create and persist a segment (201) |
| `GET` | `/segments` | Bearer | List all segments (`?skip=0&limit=50`) |
| `GET` | `/segments/{id}` | Bearer | Get single segment |
| `PATCH` | `/segments/{id}` | Bearer | Update name, description, or conditions |
| `DELETE` | `/segments/{id}` | Bearer | Delete segment (204) |
| `GET` | `/segments/{id}/preview` | Bearer | Refresh audience count for saved segment |

### Campaigns

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/campaigns/receipts` | **None** | Delivery receipt from channel service (idempotent, always 200) |
| `POST` | `/campaigns` | Bearer | Create DRAFT campaign (201) |
| `GET` | `/campaigns` | Bearer | List all campaigns (`?skip=0&limit=50`) |
| `GET` | `/campaigns/{id}` | Bearer | Get single campaign with all counters |
| `PATCH` | `/campaigns/{id}` | Bearer | Update name/template (DRAFT only; 409 otherwise) |
| `DELETE` | `/campaigns/{id}` | Bearer | Delete campaign (DRAFT only; 204) |
| `POST` | `/campaigns/{id}/launch` | Bearer | DRAFT → RUNNING; dispatch starts in background |
| `GET` | `/campaigns/{id}/logs` | Bearer | List communication logs (`?skip=0&limit=100`) |

### AI Agent

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/agent/conversations` | Bearer | Start a new AI conversation (201) |
| `POST` | `/agent/conversations/{id}/message` | Bearer | Send a follow-up message (multi-turn) |
| `GET` | `/agent/conversations` | Bearer | List user's conversations (`?skip=0&limit=50`) |
| `GET` | `/agent/conversations/{id}` | Bearer | Get conversation with readable message history |

### Meta

| Method | Path | Auth | Description |
|---|---|---|---|
| `GET` | `/health` | None | `{"status":"ok","service":"xeno-crm"}` |

### Channel Service (port 8001)

| Method | Path | Auth | Description |
|---|---|---|---|
| `GET` | `/health` | None | `{"status":"ok","service":"channel-service"}` |
| `POST` | `/dispatch` | None | Accept a message for simulated delivery (202 Accepted) |

---

## 8. Known TODOs

No `TODO`, `FIXME`, or `HACK` comments exist in the codebase (verified by grep). The gaps below are **missing features**, not outstanding bugs:

| # | Area | Description |
|---|---|---|
| 1 | **Orders API** | No endpoint to ingest new orders. `total_spend`, `visit_count`, `last_order_at` are only set by the seed script. Segment rules based on these fields won't reflect real-time data until this is built. |
| 2 | **Customers API** | No endpoint to create, update, or delete customers. No bulk import (CSV/JSON). |
| 3 | **Receipt auth** | `POST /campaigns/receipts` accepts any JSON with a valid `log_id`. In production, the channel service should sign requests with a shared secret; the CRM should verify the signature. |
| 4 | **Campaign queue for large audiences** | `BackgroundTask` keeps dispatch in memory. If the server restarts mid-campaign, in-flight dispatches are lost and counters will be permanently under-counted. |
| 5 | **Segment delete guard** | `DELETE /segments/{id}` will fail with a MySQL FK violation if any campaign references that segment. The router does not check this before attempting deletion. |
| 6 | **AI conversation ownership on start** | `POST /agent/conversations` creates a new conversation but a passed `conversation_id` of a different user is not validated (it is validated on the `/message` endpoint). Edge case only. |
| 7 | **`updated_at` on `ai_conversations`** | The `onupdate=func.now()` trigger works in synchronous SQLAlchemy but may not fire automatically with async sessions and `flush()` without explicit `expire_on_commit`. Verify this fires correctly. |
| 8 | **No pagination on comm logs list** | `GET /campaigns/{id}/logs` returns up to 100 rows. Large campaigns will need cursor-based pagination. |
| 9 | **Gemini model singleton** | `_MODEL` in `runner.py` is a module-level singleton configured at first use. If `GEMINI_API_KEY` changes at runtime (e.g., in tests), the old key is retained until the process restarts. |
| 10 | **`rcs` channel in channel service** | `CampaignChannel.rcs` is a valid enum value and can be used to create campaigns, but the channel service dispatcher does not handle it distinctly from email/sms (all channels follow the same simulation path). |

---

## 9. Frontend Requirements

The frontend does not exist yet. Below is a specification for what needs to be built, based on the API surface and the agent workflow.

### Pages / Views

#### 1. Login
- Email + password form → `POST /auth/login`
- Store Bearer token in `localStorage` or `httpOnly` cookie
- Redirect to Dashboard on success

#### 2. Dashboard
- Summary cards: total customers, active campaigns, messages sent today
- Campaign list table (status, channel, audience, sent/delivered/opened/failed counts)
- Links to Campaign Detail and Segment Builder

#### 3. Segment Builder
- Visual condition tree editor (AND/OR groups, drag-to-nest)
- "Preview Audience" button → `POST /segments/preview` (debounced; shows count + sample table)
- Save button → `POST /segments`
- Edit existing → `PATCH /segments/{id}`

#### 4. Campaign Wizard
- Step 1: Select or create segment
- Step 2: Name campaign, write message template (live placeholder preview), select channel
- Step 3: Confirm — shows audience size, rendered sample message
- Step 4: Save as DRAFT → `POST /campaigns`
- Launch button → `POST /campaigns/{id}/launch` (confirmation modal)

#### 5. Campaign Detail
- Header: name, status badge, channel, launched_at
- Live delivery counters (poll `GET /campaigns/{id}` every 5 s while RUNNING):
  - Total → Sent → Delivered → Opened → Read → Clicked
  - Failed (shown separately)
  - Delivery rate, open rate, click rate
- Communication Logs table (`GET /campaigns/{id}/logs`)

#### 6. AI Chat Interface
- Persistent sidebar or full-page chat view
- First message → `POST /agent/conversations` (stores returned `conversation_id`)
- Subsequent messages → `POST /agent/conversations/{id}/message`
- Render `tool_calls` array as collapsible "Thinking..." blocks showing which tools ran and their results
- Approval prompt ("Shall I launch? Reply YES") rendered as a styled action card, not plain text
- Conversation list sidebar from `GET /agent/conversations`

### Technical recommendations

- **Framework:** Next.js 14+ (App Router) or React 18 + React Router
- **State:** TanStack Query (React Query) for server state; Zustand for auth token
- **UI:** shadcn/ui + Tailwind CSS (matches the "mini CRM" aesthetic)
- **Segment editor:** react-querybuilder or a custom recursive component
- **Charts:** Recharts or Chart.js for delivery funnel visualization
- **Auth token:** Store in `httpOnly` cookie if possible (avoids XSS risk with `localStorage`)

---

## 10. Deployment Checklist

### Pre-deploy

- [ ] Replace `JWT_SECRET` with a cryptographically random 64-character string
- [ ] Set `GEMINI_API_KEY` in the production environment (not committed to git)
- [ ] Create the MySQL database and dedicated DB user with least-privilege grants
- [ ] Run `alembic upgrade head` against the production database
- [ ] (Optional) run `python -m scripts.seed` to create initial demo data
- [ ] Confirm `CHANNEL_SERVICE_URL` and `CRM_BASE_URL` point to production hostnames
- [ ] Add receipt webhook signing (TODO #3 above) before exposing to the internet

### Infrastructure

- [ ] Provision MySQL 8.0+ (RDS, Cloud SQL, PlanetScale, or self-hosted)
- [ ] Containerise CRM backend:
  ```dockerfile
  FROM python:3.11-slim
  WORKDIR /app
  COPY requirements.txt .
  RUN pip install --no-cache-dir -r requirements.txt
  COPY . .
  CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
  ```
- [ ] Containerise channel service (same base image, `CMD` points to `channel_service.main:app --port 8001`)
- [ ] Both containers must share a network so channel service can reach CRM on `CRM_BASE_URL`
- [ ] Set `--workers N` (or Gunicorn + Uvicorn workers) for the CRM backend; keep a single channel service worker (shared asyncio loop handles concurrency)

### Environment

- [ ] Use a secrets manager (AWS Secrets Manager, GCP Secret Manager, or Vault) for `JWT_SECRET` and `GEMINI_API_KEY`
- [ ] Pass secrets as environment variables at container start; never bake them into images
- [ ] Set `DATABASE_PASSWORD` from the secrets manager

### Operations

- [ ] Add HTTPS termination (nginx reverse proxy or load balancer with TLS)
- [ ] Add structured logging (replace `pass` in channel service exception blocks with `logging.exception(...)`)
- [ ] Set up health-check probes on `/health` for both services
- [ ] Configure connection pool limits: `pool_size=10, max_overflow=20` (already set in `app/database.py`)
- [ ] Monitor campaign dispatch: add an alert if `failed_count / total_count > 0.20` for any campaign
- [ ] Before scaling CRM to multiple replicas: move `BackgroundTask` dispatch to a proper job queue (Celery + Redis, or Cloud Tasks) — otherwise multiple workers might double-dispatch the same campaign

### Before going to production

- [ ] Build and deploy the frontend (see §9)
- [ ] Implement customer and order ingestion APIs (see pending modules §3)
- [ ] Add the receipt webhook signature check (TODO #3)
- [ ] Load-test campaign dispatch with a 10K-customer segment to validate memory and latency

---

## File Tree (significant files)

```
xeno-crm-backend/
├── .env                          ← not committed; create from §4
├── alembic.ini
├── pytest.ini
├── requirements.txt
├── requirements-dev.txt
├── PROJECT_STATUS.md             ← this file
│
├── alembic/
│   ├── env.py
│   └── versions/
│       └── 001_initial_schema.py
│
├── app/
│   ├── main.py                   ← FastAPI app, router registration
│   ├── config.py                 ← Settings (pydantic-settings, reads .env)
│   ├── database.py               ← AsyncEngine, AsyncSessionLocal, Base
│   │
│   ├── models/
│   │   ├── enums.py              ← CampaignChannel, CampaignStatus, CommStatus, COMM_STATUS_TRANSITIONS
│   │   ├── user.py
│   │   ├── customer.py
│   │   ├── order.py
│   │   ├── segment.py
│   │   ├── campaign.py
│   │   ├── communication_log.py
│   │   └── ai_conversation.py
│   │
│   ├── schemas/
│   │   ├── auth.py
│   │   ├── segment.py            ← RuleGroup, Condition, SegmentCreate/Out, PreviewRequest/Response
│   │   ├── campaign.py           ← CampaignCreate/Update/Out
│   │   ├── communication_log.py  ← ReceiptRequest/Response, CommLogOut
│   │   └── agent.py              ← ChatRequest/Response, ConversationOut, ToolCallRecord
│   │
│   ├── lib/
│   │   ├── auth.py               ← hash_password, verify_password, create_access_token, get_current_user
│   │   └── rule_engine.py        ← build_filter() → SQL WHERE, evaluate() → Python bool
│   │
│   ├── repositories/
│   │   ├── segment.py            ← preview_conditions, create, get_by_id, list_all, update, delete
│   │   ├── campaign.py           ← create, get_by_id, list_all, update_campaign, set_running, set_completed
│   │   └── communication_log.py  ← create_bulk, get_by_id, apply_receipt, increment_campaign_counter
│   │
│   ├── services/
│   │   └── campaign.py           ← render_message, launch(), dispatch_campaign(), _dispatch_to_channel_service()
│   │
│   ├── routers/
│   │   ├── auth.py               ← POST /auth/login, GET /auth/me
│   │   ├── segments.py           ← /segments/*
│   │   ├── campaigns.py          ← /campaigns/*
│   │   └── agent.py              ← /agent/conversations/*
│   │
│   └── agent/
│       ├── runner.py             ← run_turn(), Gemini loop, history serialisation
│       └── tools/
│           ├── definitions.py    ← CRM_TOOLS (5 FunctionDeclarations)
│           └── executor.py       ← ToolExecutor.run() → repo/service calls
│
├── channel_service/
│   ├── main.py                   ← FastAPI app, POST /dispatch
│   ├── config.py                 ← ChannelServiceSettings
│   └── dispatcher.py             ← simulate_delivery(), _callback()
│
├── scripts/
│   └── seed.py                   ← Faker-based demo data seeder
│
└── tests/
    ├── test_rule_engine.py        ← 73 pure-Python tests
    ├── test_campaign_lifecycle.py ← 78 pure-Python tests
    └── test_e2e_campaign.py       ← 1 MySQL integration test
```
