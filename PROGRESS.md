# Project Implementation Progress

## Current Status: Phase 1 Complete

---

### Phase 0: Monorepo Foundation & Infrastructure Setup (Complete)

#### What Exists:
1. **Monorepo Structure**:
   - `apps/api`: FastAPI REST backend with structured JSON logging and `/health` route.
   - `apps/gateway`: Gateway folder with `scripts/test_pipeline.py` verifying Sarvam TTS, STT, and LLM.
   - `apps/web`: Frontend directory placeholder for Next.js 14.
   - `packages/shared`: Shared SQLAlchemy 2 models (`Plan`, `Organization`, `User`, `Membership`, `ApiKey`) and database session manager.
   - `infra/`: `docker-compose.yml` and Alembic database migrations.
   - `docs/schema/`: SQL reference files (01-07) serving as the database source of truth.
2. **Infrastructure**:
   - PostgreSQL 16 with `pgvector`, `citext`, and `pgcrypto` extensions.
   - Redis 7.
   - MinIO S3-compatible storage (`cgr.dev/chainguard/minio:latest`).
   - Named volumes and health checks configured and passing.
3. **Database & Migrations**:
   - Alembic migration `0001_initial_identity.py` applied cleanly.
   - Row-Level Security (RLS) policies active on tenant tables (`memberships`, `api_keys`).
4. **CI/CD & Developer Tooling**:
   - `.github/workflows/ci.yml` running lint, type-check, migrations, and tests on Python 3.12.
   - `Makefile` with targets: `up`, `down`, `migrate`, `test`, `lint`, `format`.
   - `pyproject.toml` configuring Ruff, Mypy, and Pytest.
   - Root `.env` maintained and ignored by `.gitignore`; `.env.example` committed.

---

### Phase 1: Local Voice Pipeline Prototype & Sarvam Adapters (Complete)

#### What Exists:
1. **Provider Abstraction Layer** (`apps/gateway/providers/`):
   - `base.py`: Formal abstract interfaces (`STTProvider`, `LLMProvider`, `TTSProvider`) and `STTEvent` data model.
   - `sarvam.py`: Production-grade adapters implementing:
     - `SarvamSTTProvider`: Real-time WebSocket streaming with `saaras:v3-realtime` (`wss://api.sarvam.ai/speech-to-text-realtime/ws`), real-time partials, VAD events, and automatic fallback to `saaras:v3` batch REST.
     - `SarvamLLMProvider`: Incremental SSE token streaming (`stream=True`) and complete execution using `sarvam-105b-conversations` (`https://api.sarvam.ai/v1/chat/completions`).
     - `SarvamTTSProvider`: Progressive WebSocket streaming (`wss://api.sarvam.ai/text-to-speech/ws`) yielding raw 16-bit linear PCM (`linear16`) audio chunks at 22,050 Hz using `bulbul:v3`, with automatic fallback to batch REST WAV synthesis.
     - Speaker registry with native Indic defaults (`kavitha` for `te-IN`, `aditya` for `hi-IN`, `valluvar` for `ta-IN`, `sapna` for `kn-IN`, `anushka` for `bn-IN`).
2. **Natural TTS Clause Chunker** (`apps/gateway/providers/chunker.py`):
   - Splits streamed LLM tokens on sentence terminals (`.`, `?`, `!`), Indic dandas (`।`, `॥`), and clauses (`,`, `;`).
   - Prevents tiny fragments on weak delimiters (enforces minimum character count) and protects decimal numbers (e.g. `3.14`).
3. **Local VAD & Barge-In Interruption Engine** (`apps/gateway/providers/vad.py`):
   - Pure-Python + NumPy adaptive RMS energy and zero-crossing rate VAD that operates without unverified or blocked C-extension DLLs.
   - Turn detector identifying speech onset and silence timeout (600ms).
   - Barge-in controller detecting speech during agent audio playback, immediately clearing the audio buffer, aborting active synthesis tasks, and truncating conversation history to only the text actually spoken prior to interruption.
4. **Smoke Verification Scripts** (`apps/gateway/scripts/`):
   - `smoke_stt.py`: Verifies STT streaming partials and batch transcription in Telugu and Hindi.
   - `smoke_llm.py`: Verifies streaming LLM token arrival, TTFT, and non-streaming completion.
   - `smoke_tts.py`: Verifies WebSocket linear16 audio streaming, TTFAB, and saves verified `.wav` files.
5. **Interactive Full-Duplex Local Voice Loop** (`apps/gateway/scripts/local_voice_loop.py`):
   - Full live mic-to-speaker voice loop with real-time VAD, streaming STT, streaming LLM, progressive TTS, and barge-in.
   - Includes `--list-devices`, `--mic`, `--speaker-device`, and `--ignore-mic-during-tts` (echo guard for non-headphone setups).
   - Outputs a comprehensive per-turn latency benchmark reporting metrics both from the end-of-silence trigger (system latency) and from the last speech frame (user-perceived latency).
6. **Automated Unit Tests** (`apps/gateway/tests/`):
   - `test_chunker.py`: 6 tests verifying punctuation splits, dandas, decimal protection, and fragment avoidance.
   - `test_vad_barge_in.py`: 3 tests verifying speech detection, turn endpointing, and barge-in spoken text truncation without requiring hardware.

#### Hardware Diagnostics & Incident Log (Phase 1 Local Voice Loop):
- **Reported Issue**: When running `python apps/gateway/scripts/local_voice_loop.py --debug --mic 1` or `--mic 5`, the loop printed the startup banner, reached `Press Ctrl+C to exit. Start speaking into your microphone...`, and produced no audio playback or live meter animation.
- **Root Cause Identified**:
  1. **Thread-Safety Violation in Audio Capture**: PortAudio executes `_mic_callback` on a native background C-thread. It called `self.mic_queue.put_nowait(...)` directly into an `asyncio.Queue`. In Python 3.13 on Windows (ProactorEventLoop), mutating an asyncio queue from a non-loop OS thread does not signal the I/O completion port (IOCP), leaving `await self.mic_queue.get()` blocked indefinitely and starving the VAD engine of incoming mic frames.
  2. **Queue Loop Binding**: `self.mic_queue` was created in `LocalVoicePipeline.__init__` before `asyncio.run()` initialized the actual running event loop.
  3. **Console Stream Buffering**: Standard output was buffered when stream properties were altered, preventing the live `[VAD METER]` bar from rendering smoothly.
- **Resolution Implemented in `apps/gateway/scripts/local_voice_loop.py`**:
  - Bound `self.loop = asyncio.get_running_loop()` dynamically at the start of `run()`.
  - Re-anchored `self.mic_queue` and `self.speaker_queue` directly inside the running loop.
  - Replaced raw `put_nowait` in `_mic_callback` with `self.loop.call_soon_threadsafe(self.mic_queue.put_nowait, bytes(indata))`.
  - Added full exception catching and traceback logging inside `_process_turn()` so runtime issues in STT/LLM/TTS are surfaced immediately rather than silently aborting.
  - Enforced `flush=True` across all startup prints and debug meter updates.

#### How to Run:
```bash
# 1. Run unit tests
python -m pytest apps/gateway/tests -v

# 2. Run lint and type checking
python -m ruff check --no-cache .
python -m mypy apps/api packages/shared apps/gateway/providers

# 3. List audio hardware devices
python apps/gateway/scripts/local_voice_loop.py --list-devices

# 4. Run individual smoke tests (Telugu or Hindi)
python apps/gateway/scripts/smoke_llm.py --lang te-IN
python apps/gateway/scripts/smoke_tts.py --lang te-IN --out smoke_tts_te.wav
python apps/gateway/scripts/smoke_stt.py --lang te-IN --file smoke_tts_te.wav

python apps/gateway/scripts/smoke_llm.py --lang hi-IN
python apps/gateway/scripts/smoke_tts.py --lang hi-IN --speaker aditya --out smoke_tts_hi.wav
python apps/gateway/scripts/smoke_stt.py --lang hi-IN --file smoke_tts_hi.wav

# 5. Run live local voice loop (Headphones assumed)
python apps/gateway/scripts/local_voice_loop.py --lang te-IN

# If using external speakers instead of headphones (echo guard):
python apps/gateway/scripts/local_voice_loop.py --lang te-IN --ignore-mic-during-tts
```

---

### Next Up: Phase 2 (Telephony Integrations - Exotel & Plivo Adapters)

- **Goal**: Build inbound and outbound telephony provider adapters for Exotel and Plivo to bridge voice calls into our streaming gateway.
- **Execution Plan**:
  - Define telephony provider abstractions (`TelephonyProvider`, `CallSession`, `AudioStreamProtocol`).
  - Implement Exotel adapter (call control APIs and media streaming WebSockets).
  - Implement Plivo adapter (AudioStream XML / WebSocket bidirectional media stream).
  - Add mock telephony test scripts to simulate carrier call initiation and media negotiation.

---

## Roadmap Checklist (Phases 1 to 9)

- [x] **Phase 0**: Monorepo Foundation, Docker Compose, Initial Identity Schema & Migrations, CI
- [x] **Phase 1**: Provider Abstraction Layer & Sarvam Voice Adapters (STT, LLM, TTS)
- [ ] **Phase 2**: Telephony Integrations (Exotel & Plivo Inbound/Outbound Adapters)
- [ ] **Phase 3**: Real-Time Voice Streaming Gateway (`apps/gateway` WebSockets & Barge-In)
- [ ] **Phase 4**: Database Schema Expansion (Agents, Knowledge Base, Telephony, Campaigns, Calls, Billing from `docs/schema/`)
- [ ] **Phase 5**: Management REST API (`apps/api` - Auth, Org Multi-Tenancy, Agent Management, Telephony Routing)
- [ ] **Phase 6**: Asynchronous Workers (ARQ - Outbound Campaign Dispatch, Call Analytics, Recording Ingestion)
- [ ] **Phase 7**: Financial Ledger, Wallet (Paise) & Usage Metering
- [ ] **Phase 8**: Web Dashboard (`apps/web` - Next.js 14, Tailwind, shadcn/ui, Agent Builder, Call Logs)
- [ ] **Phase 9**: End-to-End System Testing, Load Testing & Production Deployment Hardening
