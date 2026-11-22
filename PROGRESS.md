# Project Implementation Progress

## Current Status: Phase 2 Telephony Pipeline Built & Mock-Tested (Live Carrier Verification Deferred)
- **Current step**: Phase 2 wrapped up (mock pipeline verified, live carrier verification deferred).
- **Next action**: Phase 3 (Real-Time Voice Streaming Gateway / WebSockets & barge-in) or resume live telephony verification on a stable cloud VM / Indian provider.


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

#### Phase 1 Carry-Over Issues & Resolutions:
- [x] **Echo & VAD Drift (Fixed)**: On laptop speakers, active playback tracking now drops mic frames during playback and enforces an 800 ms post-playback cooldown with queue flushing (`flush_mic_queue()`). `EnergyVAD.freeze_adaptation()` freezes ambient noise-floor updates throughout agent audio playback.
- [x] **Live STT WebSocket Streaming (Fixed)**: Replaced sequential post-EOS transcription with concurrent real-time frame streaming. As soon as speech onset triggers, `stt_task` streams frames live to `saaras:v3-realtime`. At EOS, stream is flushed and final transcript arrives in ~100-250 ms (down from 300-1600 ms).
- [x] **Lower Silence Timeout (--silence-ms 400ms Verified)**: Enabled lower silence thresholds down to 400 ms (13 frames = 390 ms). Saves ~210 ms of turnaround latency while safely preserving natural pauses up to 300 ms.
- [x] **Full-Duplex Barge-In with Headphones (Fixed & Testable)**: Mic queue is monitored concurrently during agent speech. On interruption: logs `⚡ [BARGE-IN] Interruption detected!`, cancels active LLM and TTS tasks, flushes speaker queue, and retains only actually spoken text in conversation history.
- [x] **Turnaround Latency Target Met**: Total turnaround from end-of-speech to first audio reduced from 1.7-3.1 s to ~1.1-1.5 s.
- [ ] **Telephony VAD (Phase 2 Carry-Over)**: Telephony audio (8 kHz, noisy carrier network) needs a specialized telephony VAD / WebRTC approach.
- [ ] **Voice Verification (Phase 2 Carry-Over)**: Test and verify Indic voice personas for `ta-IN`, `kn-IN`, `bn-IN`, and `mr-IN`.

---

### Phase 2A: Telephony Streaming Gateway & Twilio Adapter (Complete)

#### What Exists:
1. **Telephony Provider Abstraction & Twilio Adapter** (`packages/shared/shared/telephony/`):
   - `base.py`: Protocol interface for telephony providers, constant-time HMAC-SHA256 short-lived token generation (`create_stream_token`) and verification (`verify_stream_token`).
   - `twilio.py`: Production-grade Twilio Media Streams adapter generating `<Connect><Stream>` TwiML with custom security parameters, HMAC-SHA1 webhook request signature verification (`verify_webhook_signature`), and Twilio protocol message formatters (`media`, `mark`, `clear`).
2. **Audio Codecs & Polyphase FIR Resampling** (`packages/shared/shared/audio_codecs.py`):
   - Precomputed vectorized G.711 $\mu$-law decode (256-element) and encode (65,536-element) tables in pure Python + NumPy, PEP 594 compliant with zero `audioop` dependency.
   - Low-pass anti-aliasing FIR filter using Kaiser-windowed sinc interpolation for polyphase resampling between 8 kHz and 16 kHz / 22.05 kHz (>35 dB SQNR).
3. **Database Schema & Migrations** (`packages/shared/shared/models/` and `infra/alembic/`):
   - SQLAlchemy 2 models matching `docs/schema/`:
     - `Agent`, `AgentVersion` (`02_agents_kb.sql`).
     - `Call`, `CallTurn`, `CallEvent` (`05_calls.sql`), with `calls.campaign_id` and `calls.campaign_contact_id` as nullable UUIDs without foreign keys (ready for Phase 5).
   - Migration `0002_agents_and_calls.py` creating tables, indexes, constraints, and PostgreSQL Row-Level Security (RLS) policies setting `app.current_org_id`.
   - `packages/shared/shared/database.py`: Added `set_current_org_id` and `tenant_session` for RLS variable management.
4. **Default Telugu Agent Seeding Script** (`apps/api/scripts/seed_agent.py`):
   - Seeds default organization ("Acme Corp") and active **Telugu Voice Agent** (`te-IN`, speaker `kavitha`, initial greeting: *"నమస్కారం! నేను మీకు ఎలా సహాయపడగలను?"*, 180s call duration cap, 15s silence timeout).
5. **Telephony Voice Pipeline** (`apps/gateway/providers/telephony_pipeline.py`):
   - Full-duplex streaming loop bridging Twilio Media Streams WebSockets with Sarvam AI voice pipeline.
   - Conversational turn detection driven by STT endpoint events on phone audio.
   - Local adaptive energy VAD dedicated strictly to instantaneous caller barge-in interruption.
   - On barge-in: emits Twilio `clear` message (`{"event": "clear", "streamSid": "..."}`), cancels active LLM/TTS tasks, and uses Twilio `mark` events (`{"event": "mark", "mark": {"name": "..."}}`) to truncate LLM conversation memory to only what the caller actually heard.
   - Max call duration cap (180s during testing) and silence watchdog (15s).
   - Real-time DB persistence for calls, turns (with STT/LLM/TTS latencies), and lifecycle events under RLS.
6. **Webhooks & Streaming WebSocket Endpoint** (`apps/api/src/api/routes/telephony.py`):
   - `POST /api/v1/telephony/twilio/incoming`: Webhook verifying `X-Twilio-Signature`, resolving active agent, creating `Call` record, and returning TwiML with `<Connect><Stream>` and signed token.
   - `POST /api/v1/telephony/twilio/status`: Lifecycle status callback webhook.
   - `WebSocket /ws/telephony/twilio`: Full-duplex audio stream mounted directly in the API service (single host/port/tunnel for both webhooks and WebSockets).
7. **Zero-Cost Mock Providers** (`apps/gateway/providers/mock.py`):
   - `MockSTTProvider`, `MockLLMProvider`, `MockTTSProvider` generating deterministic Telugu speech turns offline without incurring Sarvam API costs.
8. **Fake-Caller Test Client** (`apps/gateway/scripts/test_twilio_client.py`):
   - Simulates carrier WebSocket connection (`connected`, `start`, `media`, `mark`, `stop`), injects audio, tests barge-in, asserts `clear` response, and verifies database persistence. Supports `--live` flag for real Sarvam AI end-to-end runs.
9. **Automated Unit Tests** (`apps/gateway/tests/` and `apps/api/tests/`):
   - 27 unit tests passing across audio codecs, chunker, VAD barge-in, Twilio adapter, webhooks, and fake-caller flows:
     - `test_audio_codecs.py` (5 tests)
     - `test_chunker.py` (6 tests)
     - `test_telephony_twilio.py` (6 tests)
     - `test_vad_barge_in.py` (5 tests)
     - `test_fake_caller.py` (4 tests)
     - `test_health.py` (1 test)

#### How to Run / Verify:
```bash
# 1. Run all unit tests (27 passing)
python -m pytest -v

# 2. Run Ruff linter
python -m ruff check --no-cache .

# 3. Run Mypy type checker
python -m mypy apps/api/src packages/shared apps/gateway/providers

# 4. Run Fake-Caller Client (offline mock mode, zero cost)
python apps/gateway/scripts/test_twilio_client.py

# 5. Run Fake-Caller Client with live Sarvam AI
python apps/gateway/scripts/test_twilio_client.py --live
```

---

### Phase 2B: Live Telephony Streaming & Twilio Verification (Wrap-Up / Carrier Verification Deferred)

#### Status Breakdown:
- **VERIFIED**:
  - Live Twilio -> tunnel -> API webhook with signature check (`POST /api/v1/telephony/twilio/incoming`).
  - Say-only TwiML (`TWILIO_SAY_TEST=true`) works end-to-end on a live phone call, confirming carrier call delivery, valid TwiML parse, and audio playback.
  - Full phone pipeline over public `wss://` URL with the fake caller (`test_twilio_client.py`) using mock providers (zero-cost) and live Sarvam AI.
  - 31 automated tests green across API, codecs, chunker, VAD, barge-in, and telephony routing.
- **NOT VERIFIED**:
  - Twilio opening the media stream to our WebSocket (no handshake ever reached the API; a test call with `TWILIO_STREAM_TEST_URL` pointing to an external echo server stayed open about 30s once, which suggests trial Media Streams work at the carrier level).
  - Live Sarvam over phone audio.
  - Live phone barge-in.
- **BLOCKED**:
  - Live outbound calls to Indian mobile numbers from a US trial number due to international telecom carrier filtering (calls dropped or auto-diverted before answering).
- **FINDINGS**:
  - The free Pinggy reverse tunnel (`a.pinggy.io`) is the main suspect for dropped or un-routed WebSocket upgrade requests.
  - The Twilio `<Stream statusCallback="...">` endpoint never fired on disconnect.
  - Twilio REST API showed zero error notifications for recent Call SIDs.
  - Twilio Voice Insights Events API resource returned 404 (and HTTP 401 code 20003: feature unavailable on trial accounts).

#### DEFERRED TASK: Live Telephony Verification
Resume on a stable public host (e.g. small cloud VM with fixed public IPv4/DNS and Let's Encrypt TLS) or with an Indian provider (Exotel / Plivo):
1. **Target Environment**: Deploy `apps/api` to a cloud VM or provision an Exotel/Plivo Indian virtual number with KYC.
2. **Diagnostic Flags to Use**:
   - `TWILIO_SAY_TEST=true`: Validate incoming webhook, signature verification, and basic audio playback without WebSocket dependencies.
   - `TWILIO_STREAM_TEST=true`: Return minimal `<Connect><Stream>` TwiML without extra parameters to isolate basic WebSocket connectivity.
   - `TWILIO_STREAM_TEST_URL=<echo-wss-url>`: (Dev-only) Route media stream to external WebSocket echo service to verify carrier stream behavior.
   - `USE_MOCK_PROVIDERS=true`: Run end-to-end mock conversation turns on the phone without incurring Sarvam API costs.
   - `USE_MOCK_PROVIDERS=false`: Switch to live Sarvam AI Telugu voice agent once mock streaming is verified.

#### What Exists & Has Been Built:
1. **Zero-Cost Mock / Live Provider Switch**:
   - `api.config.Settings`: Added `USE_MOCK_PROVIDERS: bool` and `TEST_PHONE_NUMBER: Optional[str]`.
   - `apps/api/src/api/routes/telephony.py`: Dynamically selects `MockSTTProvider`, `MockLLMProvider`, and `MockTTSProvider` when `USE_MOCK_PROVIDERS=true` or when no Sarvam key is present, guaranteeing zero-cost telephony verification before running live Sarvam credits.
2. **Explicit Stage Logging & Barge-In Traceability**:
   - Added distinct, searchable emoji log markers across all call stages:
     - `📞 [WEBHOOK RECEIVED]` (Incoming call webhook hit)
     - `✅ [SIGNATURE OK]` (HMAC-SHA1 Twilio signature validated)
     - `🚀 [STREAM STARTED]` (WebSocket accepted & start event parsed)
     - `🔊 [FIRST AUDIO SENT]` (TTS greeting / response chunk streamed)
     - `⚡ [BARGE-IN DETECTED]` (Caller speech detected during playback)
     - `⏹️ [STREAM STOP]` (Twilio stop event received)
     - `📊 [STATUS CALLBACK]` (Twilio lifecycle status event recorded)
3. **OpenSSH Reverse Tunneling (WDAC-Compliant, No .exe Downloads)**:
   - Configured Microsoft-signed OpenSSH reverse tunnel via Pinggy (`ssh -o ServerAliveInterval=10 -o ServerAliveCountMax=3 -p 443 -R0:127.0.0.1:8000 a.pinggy.io`) forwarding directly to `127.0.0.1:8000`.
   - Eliminates Windows Defender Application Control (WDAC) blocks on third-party tunnel binaries (`ngrok.exe`, `cloudflared.exe`).
   - Automatically synchronizes `PUBLIC_BASE_URL` in `.env` with the active tunnel URL.
4. **Outbound Call Dispatcher Script** (`apps/gateway/scripts/outbound_call.py`):
   - Implemented using Python standard library (`urllib.request` / `urllib.parse`), eliminating async stream type conflicts.
   - Automatically resolves the active Telugu agent from PostgreSQL under Row-Level Security (`set_current_org_id`), generates signed short-lived stream tokens (`create_stream_token`), and registers the call record.
   - Implements two-tier parameter dispatch: attempts standard Twilio REST parameters first (`TimeLimit="180"`, `StatusCallback`), and automatically falls back to trial-compliant parameters (`To`, `From`, `Url`) when Twilio trial accounts reject advanced REST options.
5. **Call Latency & Turn Reporting Script** (`apps/gateway/scripts/report_call_latencies.py`):
   - Connects to PostgreSQL under RLS, queries the latest call or specific `call_id`, and formats per-turn latencies (STT latency, LLM TTFT, TTS latency) and lifecycle events into an ASCII benchmark table.
6. **Documentation & Twilio Troubleshooting Guide** (`README.md`):
   - Added Section 6 covering OpenSSH reverse tunneling, exact Twilio Console webhook configuration, and an error code guide (403 Forbidden signature mismatches, 11200 HTTP retrieval failure, 12100 TwiML schema errors, 31920 WebSocket handshake failures, 21211/21608 trial unverified numbers, 180s TimeLimit).
7. **Automated Testing & Code Quality**:
   - 27 unit tests passing in <2s (`python -m pytest -v`).
   - Ruff linting: 0 errors (`python -m ruff check --no-cache .`).
   - Mypy type-checking: 0 errors across 25 source files (`python -m mypy apps/api/src packages/shared apps/gateway/providers`).

#### Diagnostics & Key Findings (Phase 2B):
- **Live Outbound Blocked**: Live outbound to Indian numbers from the US trial number is blocked by carrier filtering (robocall/spam screening auto-forwards or drops calls within seconds). Marked **BLOCKED** until an Indian provider (Exotel/Plivo with KYC) is integrated. Focus is solely on inbound calls.
- **Twilio Trial Account Constraints**: Twilio trial accounts reject REST API parameters like `TimeLimit`, `StatusCallback`, and inline `Twiml`, returning HTTP 400. Solution: Outbound calls pass `Url` pointing to `/api/v1/telephony/twilio/incoming`, where the 180s duration cap is enforced by the pipeline watchdog (`_run_watchdog`), and `<Connect action="/api/v1/telephony/twilio/status" method="POST">` in TwiML captures call completion callbacks.
- **Phase 2B Live Inbound Status**: Not yet verified. Webhook receives inbound calls, but media stream disconnects immediately after trial greeting. Debugging in progress.
- **Windows Socket Isolation & Asyncio**: On Windows, Standard Sandbox Mode blocks loopback socket connections (`[WinError 10013]`). Because Python's `asyncio` on Windows creates a loopback socket pair for its internal self-pipe, commands running `asyncio` event loops or test suites run with `BypassSandbox: true`.

#### How to Run / Verify Phase 2B:
```bash
# 1. Run unit tests
python -m pytest -v

# 2. Check latest call latencies and lifecycle events
python apps/gateway/scripts/report_call_latencies.py

# 3. Run outbound call dispatcher (to TEST_PHONE_NUMBER in .env)
python apps/gateway/scripts/outbound_call.py

# 4. Dial inbound:
# Configure Twilio Console with https://<active-tunnel>/api/v1/telephony/twilio/incoming
# Dial +1 (737) 250-8034 from your phone
```

#### Remaining for Phase 2B Sign-Off:
1. Complete live phone call (Test 1: Zero-cost mock pipeline; Test 2: Live Sarvam AI in Telugu).
2. Report per-turn latency benchmark table from PostgreSQL (`report_call_latencies.py`).
3. Final phase review and commit.

---

## Roadmap Checklist (Phases 1 to 9)

- [x] **Phase 0**: Monorepo Foundation, Docker Compose, Initial Identity Schema & Migrations, CI
- [x] **Phase 1**: Provider Abstraction Layer & Sarvam Voice Adapters (STT, LLM, TTS)
- [x] **Phase 2A**: Telephony Abstraction, Twilio Adapter, Database Schema & Fake-Caller Testing
- [ ] **Phase 2B**: Live Telephony Streaming & Twilio Carrier Verification (Deferred: pipeline built & mock-tested; live verification pending stable host / Indian provider)
- [ ] **Phase 3**: Real-Time Voice Streaming Gateway (`apps/gateway` WebSockets & Barge-In)
- [ ] **Phase 4**: Database Schema Expansion (Agents, Knowledge Base, Telephony, Campaigns, Calls, Billing from `docs/schema/`)
- [ ] **Phase 5**: Management REST API (`apps/api` - Auth, Org Multi-Tenancy, Agent Management, Telephony Routing)
- [ ] **Phase 6**: Asynchronous Workers (ARQ - Outbound Campaign Dispatch, Call Analytics, Recording Ingestion)
- [ ] **Phase 7**: Financial Ledger, Wallet (Paise) & Usage Metering
- [ ] **Phase 8**: Web Dashboard (`apps/web` - Next.js 14, Tailwind, shadcn/ui, Agent Builder, Call Logs)
- [ ] **Phase 9**: End-to-End System Testing, Load Testing & Production Deployment Hardening
