# Sarvam AI Calling SaaS (B2B)

Enterprise AI voice agent platform for Indian businesses to automate inbound customer calls and outbound campaigns in Indian regional languages (Telugu, Hindi, Tamil, Kannada, Marathi, etc.) using Sarvam AI and telephony via Exotel/Plivo.

---

## 1. Monorepo Layout

```
.
├── apps/
│   ├── api/                    # FastAPI REST backend (auth, orgs, agents, campaigns, wallet, analytics)
│   │   ├── src/api/            # API routes, config, logging, and services
│   │   └── tests/              # API test suite (health checks, endpoints)
│   ├── gateway/                # Low-latency real-time voice streaming WebSocket server
│   │   └── scripts/            # Pipeline test scripts (e.g., test_pipeline.py)
│   └── web/                    # Next.js 14 frontend (Agent builder, logs, audio player, billing)
├── packages/
│   └── shared/                 # Python package for models, database utilities, and provider interfaces
│       └── shared/
│           ├── database.py     # Async and sync SQLAlchemy engines and session factories
│           └── models/         # Multi-tenant SQLAlchemy 2 models with RLS
├── docs/
│   └── schema/                 # Source-of-truth SQL reference files (01 - 07)
├── infra/
│   ├── docker-compose.yml      # Local services (PostgreSQL 16 + pgvector, Redis, MinIO)
│   └── alembic/                # Database migrations with PostgreSQL Row-Level Security
├── .github/workflows/ci.yml    # GitHub Actions CI (lint, type-check, migrations, tests)
├── .env.example                # Template environment variables
├── Makefile                    # Developer workflow automation
└── pyproject.toml              # Ruff, Mypy, and Pytest configuration
```

---

## 2. Prerequisites

- **Python**: 3.12+
- **Docker**: Docker Desktop / Engine running
- **GNU Make** (optional, standard `python -m` commands also documented below)

---

## 3. Quickstart & Run Instructions

### Step 1: Environment Configuration
Copy `.env.example` to `.env` and provide your Sarvam API Key:
```bash
cp .env.example .env
```
*(Ensure `SARVAM_API_KEY` is set in `.env`)*

### Step 2: Install Python Packages in Editable Mode
```bash
pip install -e packages/shared
pip install -e apps/api
```

### Step 3: Start Local Infrastructure
Start PostgreSQL 16 (with `pgvector`, `citext`, and `pgcrypto`), Redis, and MinIO:
```bash
make up
# Or directly: docker compose up -d
```

Verify that all 3 containers are healthy:
```bash
docker compose ps
```

### Step 4: Run Database Migrations
Apply the initial schema (identity, plans, organizations, users, memberships, api_keys, and RLS policies):
```bash
make migrate
# Or directly: python -m alembic upgrade head
```

### Step 5: Run the Test Suite
```bash
make test
# Or directly: python -m pytest -v
```

### Step 6: Code Quality & Type Checks
```bash
make lint
# Or directly:
# python -m ruff check .
# python -m mypy apps/api packages/shared
```

### Step 7: Start the FastAPI API Server
```bash
uvicorn api.main:app --reload --port 8000
```
Open [http://localhost:8000/docs](http://localhost:8000/docs) in your browser to view the interactive OpenAPI documentation or check [http://localhost:8000/health](http://localhost:8000/health).

---

## 4. Testing Sarvam AI Voice Pipeline (Telugu)

To test the real-time pipeline (TTS -> STT -> Conversational LLM in Telugu):
```bash
python apps/gateway/scripts/test_pipeline.py
```

---

## 5. Architectural Principles

1. **Multi-Tenancy & Row-Level Security (RLS)**:
   - Tenant isolation is strictly enforced at the database layer via PostgreSQL RLS policies keyed on `org_id`.
   - Every tenant-scoped table references `organizations(id)`.
2. **Financial Precision**:
   - All monetary amounts (plan pricing, wallet balances, call usage) are stored strictly in **paise as integers** (1 INR = 100 paise).
3. **Provider Abstraction**:
   - Sarvam AI, Exotel, Plivo, and MinIO/S3 integrations reside behind abstract interfaces in `packages/shared`.
4. **Database Schema Source of Truth**:
   - `docs/schema/*.sql` files serve as the immutable design reference for all SQLAlchemy models and Alembic migrations.

---

## 6. Telephony Integration & Troubleshooting (Twilio Media Streams)

### Step-by-Step Telephony Setup

#### 1. Start the API Server
The API server hosts both the inbound TwiML webhooks and the bidirectional audio WebSocket endpoint on the same port:
```bash
python -m uvicorn api.main:app --host 0.0.0.0 --port 8000
```

#### 2. Expose via SSH Reverse Tunnel (No .exe Downloads)
Windows Defender Application Control (WDAC) blocks third-party tunnel binaries (`ngrok.exe`, `cloudflared.exe`). Use Microsoft's built-in `ssh.exe` (`C:\Windows\System32\OpenSSH\ssh.exe`):
```bash
ssh -p 443 -R0:localhost:8000 a.pinggy.io
# Or alternatively:
# ssh -R 80:localhost:8000 localhost.run
```
Copy the generated `https://xxxx.pinggy.link` URL.

> [!IMPORTANT]
> Update `PUBLIC_BASE_URL` in your `.env` to match the exact tunnel URL:
> `PUBLIC_BASE_URL=https://xxxx.pinggy.link`
> Twilio calculates `X-Twilio-Signature` using the full request URL. If `PUBLIC_BASE_URL` differs (e.g. `http` instead of `https` or trailing slash discrepancies), the signature check will fail with 403 Forbidden.
> Note that whenever you restart the SSH tunnel, a new URL is assigned and `.env` must be updated.

#### 3. Configure Twilio Console
In the [Twilio Console](https://console.twilio.com) under **Phone Numbers > Manage > Active Numbers**:
1. Click your active Twilio phone number.
2. Under **Voice & Fax > A CALL COMES IN**:
   - Select **Webhook**
   - URL: `https://xxxx.pinggy.link/api/v1/telephony/twilio/incoming`
   - Method: **HTTP POST**
3. Save configuration.

#### 4. Seed the Telugu Voice Agent (If not already seeded)
```bash
python apps/api/scripts/seed_agent.py
```

#### 5. Test Live Outbound Call
To place an automated outbound test call to your verified mobile number:
```bash
python apps/gateway/scripts/outbound_call.py
# Or override destination:
python apps/gateway/scripts/outbound_call.py --to +91XXXXXXXXXX
```

---

### Common Twilio Errors & Fixes Troubleshooting

| Error Code / Symptom | Root Cause | Solution |
| :--- | :--- | :--- |
| **403 Forbidden on Webhook** | `PUBLIC_BASE_URL` in `.env` does not match the exact URL requested by Twilio. | Ensure `PUBLIC_BASE_URL` starts with `https://`, has no trailing slash, and matches the active tunnel domain. |
| **Error 11200: HTTP Retrieval Failure** | Twilio could not connect to your server. | Verify that the API server is running on port 8000 and the SSH tunnel is active. Check tunnel terminal for traffic. |
| **Error 12100: Document Parse Failure** | Malformed TwiML XML returned by webhook. | Verify that the webhook returns valid XML with `<Response><Connect><Stream...>` and UTF-8 encoding. |
| **Error 31920: Stream WebSocket Error** | Twilio failed to establish the WebSocket connection to `/ws/telephony/twilio`. | Verify WebSocket route is mounted and public tunnel supports WebSockets (Pinggy and localhost.run natively support WSS). |
| **WebSocket 1008 Policy Violation** | Stream authentication token invalid, tampered, or expired. | Token has 300s TTL. Ensure `SECRET_KEY` in `.env` matches between webhook and WebSocket server. |
| **Error 21211: Invalid 'To' Phone Number** | Phone number format rejected by Twilio carrier. | Phone numbers must strictly follow E.164 format: `+` followed by country code and digits (e.g., `+919876543210`). |
| **Error 21608: Unverified Number (Trial)** | Twilio Trial accounts can only place calls/SMS to verified numbers. | Go to [Twilio Console > Verified Caller IDs](https://console.twilio.com/us1/develop/phone-numbers/manage/verified) and add your mobile phone number. |
| **Call Terminates at Exactly 180s** | Max duration cap reached. | Expected behavior during testing. Prevents runaway carrier charges. Configurable per agent version via `max_call_seconds`. |

---

### Dev-Only Diagnostic Flags

The following settings are strictly for local debugging and diagnostics. They must remain disabled (`false` or empty) in production.

| Environment Variable | Default | Purpose & Behavior |
| :--- | :--- | :--- |
| `TWILIO_SAY_TEST` | `false` | When `true`, `/api/v1/telephony/twilio/incoming` skips database session creation and returns static say-only TwiML (`<Say>Hello, this is a test from the server...</Say>`). Used to verify HTTP tunnel connectivity and signature checks without opening WebSockets. |
| `TWILIO_STREAM_TEST` | `false` | When `true`, returns minimal `<Response><Connect><Stream url="wss://..."/></Connect></Response>` TwiML without `action` or `<Parameter>` tags to test raw carrier WebSocket connections. |
| `TWILIO_STREAM_TEST_URL` | `""` | **Development-only**. When populated (and `ENVIRONMENT=development`), points Twilio's `<Stream>` to an external WebSocket echo URL (e.g. `wss://ws.postman-echo.com/raw`) to isolate carrier-side stream dispatch from local tunnel/server issues. Ignored outside development. |

