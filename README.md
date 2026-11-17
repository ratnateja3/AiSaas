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
