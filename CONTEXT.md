# Master Context & Architectural Rules

## 1. Product Overview
- **Product**: AI calling SaaS for Indian businesses (B2B).
- **Core Value**: Customers create AI voice agents that handle inbound support/sales calls and run outbound campaigns in Indian regional languages (Telugu, Hindi, Tamil, Kannada, Marathi, etc.).
- **Voice & Language**: Powered by the Sarvam AI API.
- **Telephony**: Inbound and outbound telephony via Exotel and Plivo.

---

## 2. Technical Stack
- **Backend & APIs**: Python 3.12, FastAPI, Pydantic v2 / Pydantic Settings
- **ORM & Migrations**: SQLAlchemy 2 (async + sync), Alembic
- **Database**: PostgreSQL 16 with `pgvector`, `citext`, and `pgcrypto` extensions
- **Cache & Message Broker**: Redis 7
- **Background Tasks**: ARQ workers
- **Storage**: S3-compatible object storage (MinIO locally, AWS S3 / Cloudflare R2 in production)
- **Frontend**: Next.js 14+ (App Router), TypeScript, Tailwind CSS, shadcn/ui
- **Infrastructure**: Docker Compose

---

## 3. Monorepo Layout
```
.
├── apps/
│   ├── api/                    # FastAPI REST API (auth, orgs, agents, campaigns, wallet, analytics)
│   ├── gateway/                # Low-latency real-time voice streaming WebSocket server
│   │   └── scripts/            # Pipeline test scripts (e.g. test_pipeline.py)
│   └── web/                    # Next.js 14 App Router frontend
├── packages/
│   └── shared/                 # Python package for models, database, provider interfaces, schemas
├── infra/
│   ├── docker-compose.yml      # Local dev services (PostgreSQL 16 + pgvector, Redis, MinIO)
│   └── alembic/                # Database migrations with PostgreSQL Row-Level Security
├── docs/
│   └── schema/                 # Source of truth SQL reference files (01 - 07)
├── .github/workflows/ci.yml    # GitHub Actions CI workflow
├── .env.example                # Template environment variables
├── Makefile                    # Developer workflow automation
├── CONTEXT.md                  # This file
├── PROGRESS.md                 # Project phase tracker
└── pyproject.toml              # Ruff, Mypy, and Pytest configuration
```

---

## 4. Multi-Tenant & Security Rules
- **Multi-Tenancy**: Every tenant table MUST have an `org_id` column referencing `organizations(id)` with `ON DELETE CASCADE`.
- **Row-Level Security (RLS)**: Enforce isolation at both the application layer (SQLAlchemy query filters) and database layer via PostgreSQL RLS policies checking `org_id = NULLIF(current_setting('app.current_org_id', true), '')::uuid`.
- **Secrets Management**: Read secrets ONLY from environment variables (via `pydantic-settings`). Never hardcode or print API keys. Keep `.env` out of git and maintain `.env.example`.
- **Provider Decoupling**: Keep provider code (Sarvam AI, Exotel, Plivo, S3/MinIO) behind abstract interfaces / Protocols in `packages/shared` so providers can be mocked or swapped without touching business logic.
- **Financial Precision**: All monetary values are strictly stored as **integers in paise** (₹1.00 = 100 paise) to prevent floating-point inaccuracies.
- **Code Quality**: Write small, typed, tested modules. Add tests for each feature.

---

## 5. Working Style & Engineering Principles
- **Approval First**: Before big changes, show a short plan and wait for user approval.
- **Task Summary**: After each task, summarize what changed and how to run/verify it.
- **Minimal Dependencies**: Do not add dependencies or scaffolding that were not requested.

---

## 6. Key Decisions & Platform Notes
1. **Sarvam AI Models & Streaming Endpoints in Use**:
   - **Text-to-Speech (TTS)**: `bulbul:v3`
     - Streaming: WebSocket `wss://api.sarvam.ai/text-to-speech/ws` producing raw 16-bit linear PCM (`linear16`) at 22,050 Hz.
     - Batch Fallback: REST `https://api.sarvam.ai/text-to-speech` outputting WAV.
     - Default Indic Voices: `kavitha` (`te-IN`), `aditya` / `ritu` (`hi-IN`), `valluvar` (`ta-IN`), `sapna` (`kn-IN`), `anushka` (`bn-IN`), `aditi` (`mr-IN`).
   - **Speech-to-Text (STT)**: `saaras:v3-realtime` (Streaming) & `saaras:v3` (Batch Fallback)
     - Streaming: WebSocket `wss://api.sarvam.ai/speech-to-text-realtime/ws` streaming 16kHz linear16 PCM frames with real-time partials and server-side VAD events.
     - Batch Fallback: REST `https://api.sarvam.ai/speech-to-text` with automatic WAV header encapsulation.
   - **Chat / Conversational LLM**: `sarvam-105b-conversations`
     - Endpoint: `https://api.sarvam.ai/v1/chat/completions` with SSE token streaming (`stream=True`) for low Time-to-First-Token (TTFT) conversational dialogue.
2. **Audio, VAD & Barge-In Architecture**:
   - Audio I/O powered by `sounddevice` with prebuilt Windows wheels.
   - Voice Activity Detection (VAD) implemented with adaptive RMS energy and noise floor tracking in pure Python + NumPy, bypassing Windows Application Control (WDAC) DLL restrictions.
   - Barge-in interruption triggers immediate playback queue drainage, task cancellation, and truncates conversation history to only the exact text spoken prior to interruption.
   - Dual latency logging tracks latency from both the end-of-silence trigger (system turnaround) and the last speech frame (user-perceived latency).
   - TTS Clause Chunker splits on sentence terminals (`.`, `?`, `!`), Indic dandas (`।`, `॥`), and clauses (`,`, `;`), protecting decimals (e.g. 3.14) and preventing 1-2 word fragments.
3. **Windows Execution Note**:
   - Run CLI tools via `python -m` (e.g., `python -m pytest`, `python -m alembic`, `python -m ruff`, `python -m mypy`). Windows Defender Application Control / WDAC policies block `.exe` script wrappers in user directories, while `python -m` invokes the interpreter directly and runs cleanly.
   - Avoid SQLite cache contention in OneDrive folders by configuring `sqlite_cache = false` for mypy and `--no-cache` for ruff.
4. **Database Schema Source of Truth**:
   - The files in `docs/schema/` (`01_identity.sql` through `07_integrations_compliance.sql`) are the authoritative source of truth for the database design.
   - Implement them using SQLAlchemy 2 models and Alembic migrations. Never invent tables or columns that differ from them without user approval.
