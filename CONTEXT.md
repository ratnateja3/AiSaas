# Master Context & Architectural Rules

## 1. Product Overview
- **Product**: AI calling SaaS for Indian businesses (B2B).
- **Core Value**: Customers create AI voice agents that handle inbound support/sales calls and run outbound campaigns in Indian regional languages (Telugu, Hindi, Tamil, Kannada, Marathi, etc.).
- **Voice & Language**: Powered by the Sarvam AI API. Default seed agent is **Telugu** (`te-IN`, `kavitha`, greeting: *"నమస్కారం! నేను మీకు ఎలా సహాయపడగలను?"*), though language remains configurable per agent.
- **Telephony**: Telephony abstracted behind the `TelephonyProvider` Protocol. The **Twilio adapter** (Twilio Media Streams) is implemented first for development/testing using a trial account without Indian KYC blockers; Exotel and Plivo adapters follow once enterprise KYC verification is complete.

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
5. **Telephony Audio Codecs & Streaming Architecture**:
   - Twilio Media Streams delivers 8 kHz $\mu$-law audio. Handled via vectorized precomputed lookup tables (256-element decode, 65,536-element encode) in pure Python + NumPy, avoiding the removed `audioop` module in Python 3.13.
   - Low-pass polyphase FIR resampler using Kaiser-windowed sinc interpolation handles any arbitrary sample-rate translation (e.g. 8k <-> 16k, 22.05k -> 8k) with >35 dB SQNR.
   - STT endpoint events govern conversational turn detection on phone audio; adaptive energy VAD is reserved strictly for instantaneous caller barge-in.
   - On barge-in interruption, the gateway emits Twilio's `clear` message (`{"event": "clear", "streamSid": "..."}`), cancels ongoing generation, and uses Twilio `mark` events (`{"event": "mark", "mark": {"name": "..."}}`) to truncate LLM conversation memory to only what the caller actually heard.
6. **Execution & Windows Network Isolation**:
   - CLI tools run via `python -m` (e.g. `python -m pytest`, `python -m ruff`, `python -m mypy`).
   - On Windows, Standard Sandbox Mode blocks loopback socket connections (`[WinError 10013]`). Because Python's `asyncio` on Windows creates a loopback socket pair for its internal self-pipe, commands running `asyncio` event loops or test suites must run with `BypassSandbox: true`.

---

## 7. Session Protocol
- **Cadence**: After each completed step, update the "Current step / Next action" lines in `PROGRESS.md` and make a git commit (`wip:` prefix is fine if tests are not green yet). Never wait until the end of a phase.
- **Pre-commit safety**: Before every commit run `git status`; never commit `.env`, `sessions/`, `*.wav`, tokens or any credential. Commit locally only; never push unless explicitly asked.
- **Session start**: At the start of every session, read `CONTEXT.md` and `PROGRESS.md`, run `git status` and `git diff --stat`, and state what looks unfinished before changing anything.

