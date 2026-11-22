import logging
import os
import uuid
from datetime import UTC, datetime
from typing import Optional
from urllib.parse import parse_qsl, urlparse

from fastapi import (
    APIRouter,
    Header,
    HTTPException,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from sqlalchemy import select

from api.config import get_settings
from apps.gateway.providers.mock import MockLLMProvider, MockSTTProvider, MockTTSProvider
from apps.gateway.providers.sarvam import (
    SARVAM_LLM_MODEL,
    SARVAM_STT_STREAMING_MODEL,
    SARVAM_TTS_MODEL,
    SarvamLLMProvider,
    SarvamSTTProvider,
    SarvamTTSProvider,
)
from apps.gateway.providers.telephony_pipeline import TelephonyVoicePipeline
from shared.database import get_async_session_factory, set_current_org_id
from shared.models.agents import Agent, AgentVersion
from shared.models.calls import Call
from shared.telephony import (
    TwilioTelephonyProvider,
    create_stream_token,
    verify_stream_token,
)

logger = logging.getLogger("api.routes.telephony")
router = APIRouter(tags=["Telephony"])
settings = get_settings()
twilio_provider = TwilioTelephonyProvider()


def is_twilio_say_test_enabled() -> bool:
    """Reads TWILIO_SAY_TEST dynamically at request time (from environment, .env file, or settings)."""
    env_val = os.getenv("TWILIO_SAY_TEST")
    if env_val is not None:
        return env_val.strip().lower() in ("true", "1", "yes", "on")
    try:
        from dotenv import dotenv_values

        from api.config import _local_env, _root_env

        dot = dotenv_values(_root_env) or dotenv_values(_local_env)
        val = dot.get("TWILIO_SAY_TEST")
        if val is not None:
            return val.strip().lower() in ("true", "1", "yes", "on")
    except Exception:
        pass
    return bool(get_settings().TWILIO_SAY_TEST)


def is_twilio_stream_test_enabled() -> bool:
    """Reads TWILIO_STREAM_TEST dynamically at request time (from environment, .env file, or settings)."""
    env_val = os.getenv("TWILIO_STREAM_TEST")
    if env_val is not None:
        return env_val.strip().lower() in ("true", "1", "yes", "on")
    try:
        from dotenv import dotenv_values

        from api.config import _local_env, _root_env

        dot = dotenv_values(_root_env) or dotenv_values(_local_env)
        val = dot.get("TWILIO_STREAM_TEST")
        if val is not None:
            return val.strip().lower() in ("true", "1", "yes", "on")
    except Exception:
        pass
    return bool(get_settings().TWILIO_STREAM_TEST)


def get_twilio_stream_test_url() -> str:
    """Reads TWILIO_STREAM_TEST_URL dynamically at request time (dev-only; disabled outside development)."""
    if get_settings().ENVIRONMENT != "development":
        return ""
    env_val = os.getenv("TWILIO_STREAM_TEST_URL")
    if env_val is not None:
        return env_val.strip()
    try:
        from dotenv import dotenv_values

        from api.config import _local_env, _root_env

        dot = dotenv_values(_root_env) or dotenv_values(_local_env)
        val = dot.get("TWILIO_STREAM_TEST_URL")
        if val is not None:
            return str(val).strip()
    except Exception:
        pass
    return str(get_settings().TWILIO_STREAM_TEST_URL or "").strip()


@router.post("/api/v1/telephony/twilio/incoming")
async def twilio_incoming_call(
    request: Request,
    x_twilio_signature: Optional[str] = Header(None, alias="X-Twilio-Signature"),
) -> Response:
    """
    Webhook invoked by Twilio when an inbound phone call arrives.
    Verifies signature, creates Call record, and returns TwiML with <Connect><Stream>.
    """
    body_bytes = await request.body()
    form_dict = dict(parse_qsl(body_bytes.decode("utf-8")))

    call_sid = form_dict.get("CallSid", "")
    from_number = form_dict.get("From", "")
    to_number = form_dict.get("To", "")

    logger.info(f"📞 [WEBHOOK RECEIVED] Inbound call received: CallSid={call_sid}, From={from_number}, To={to_number}")

    # 1. Verify Twilio Signature
    sig_str = x_twilio_signature if isinstance(x_twilio_signature, str) else ""
    if settings.TWILIO_AUTH_TOKEN:
        public_url = settings.PUBLIC_BASE_URL.rstrip("/") + request.url.path
        is_valid = twilio_provider.verify_webhook_signature(
            url=public_url,
            post_params=form_dict,
            signature=sig_str,
            auth_token=settings.TWILIO_AUTH_TOKEN,
        )
        if not is_valid and settings.ENVIRONMENT != "development":
            logger.warning(f"❌ [SIGNATURE FAILED] Invalid Twilio webhook signature for incoming call {call_sid}")
            raise HTTPException(status_code=403, detail="Invalid request signature")
        logger.info(f"✅ [SIGNATURE OK] Twilio webhook signature verified for CallSid={call_sid}")

    public_host = urlparse(settings.PUBLIC_BASE_URL).netloc or settings.PUBLIC_BASE_URL.replace("https://", "").replace("http://", "").rstrip("/")
    stream_status_callback_url = f"{settings.PUBLIC_BASE_URL.rstrip('/')}/api/v1/telephony/twilio/stream-status"
    custom_stream_url = get_twilio_stream_test_url()

    # 2. Check for temporary STREAM TEST mode (read at request time, not import)
    if is_twilio_stream_test_enabled() or custom_stream_url:
        if custom_stream_url:
            logger.info(f"[STREAM TEST] stream url host={custom_stream_url}")
            stream_test_twiml = f'<Response><Connect><Stream url="{custom_stream_url}"/></Connect></Response>'
        else:
            logger.info(f"[STREAM TEST] stream url host={public_host}")
            stream_test_twiml = (
                f'<Response><Connect><Stream url="wss://{public_host}/ws/telephony/twilio" '
                f'statusCallback="{stream_status_callback_url}" statusCallbackMethod="POST"/></Connect></Response>'
            )
        return Response(content=stream_test_twiml, media_type="application/xml")

    # 3. Check for temporary SAY TEST mode (read at request time, not import)
    if is_twilio_say_test_enabled():
        logger.info("[SAY TEST] returned say-only TwiML")
        say_twiml = (
            "<Response>"
            "<Say>Hello, this is a test from the server.</Say>"
            '<Pause length="2"/>'
            "<Say>The test is working. Goodbye.</Say>"
            "</Response>"
        )
        return Response(content=say_twiml, media_type="application/xml")

    session_factory = get_async_session_factory()
    async with session_factory() as session:
        # 2. Resolve Agent (default to active Telugu agent)
        stmt = (
            select(Agent, AgentVersion)
            .join(AgentVersion, Agent.active_version_id == AgentVersion.id)
            .where(Agent.status == "active")
            .limit(1)
        )
        res = await session.execute(stmt)
        row = res.first()
        if not row:
            logger.error("No active agent found for incoming call")
            raise HTTPException(status_code=500, detail="No active voice agent available")

        agent, agent_version = row

        # Set RLS context for organization
        await set_current_org_id(session, agent.org_id)

        # 3. Create or Resolve Call Record
        stmt_existing = select(Call).where(Call.provider_call_sid == call_sid)
        existing_call = (await session.execute(stmt_existing)).scalar_one_or_none()
        if existing_call:
            call = existing_call
        else:
            direction = "outbound" if from_number == settings.TWILIO_PHONE_NUMBER else "inbound"
            call = Call(
                id=uuid.uuid4(),
                org_id=agent.org_id,
                agent_id=agent.id,
                agent_version_id=agent_version.id,
                direction=direction,
                from_number=from_number,
                to_number=to_number,
                provider_call_sid=call_sid,
                status="ringing",
            )
            session.add(call)
            await session.commit()

    # 4. Generate Short-Lived Signed Stream Token (5 minutes TTL)
    token = create_stream_token(
        call_id=call.id,
        agent_id=agent.id,
        secret_key=settings.SECRET_KEY,
        ttl_seconds=300,
    )

    # 5. Build WebSocket URL from PUBLIC_BASE_URL
    ws_base = settings.PUBLIC_BASE_URL.replace("http://", "ws://").replace("https://", "wss://").rstrip("/")
    stream_url = f"{ws_base}/ws/telephony/twilio"
    status_callback_url = f"{settings.PUBLIC_BASE_URL.rstrip('/')}/api/v1/telephony/twilio/status"

    twiml = twilio_provider.generate_stream_twiml(
        stream_url=stream_url,
        call_id=call.id,
        agent_id=agent.id,
        token=token,
        status_callback_url=status_callback_url,
        stream_status_callback_url=stream_status_callback_url,
    )

    logger.info(f"Stream URL host={public_host}")
    logger.info(f"Accepted inbound call {call_sid} -> call_id={call.id}, agent='{agent.name}'")
    return Response(content=twiml, media_type="application/xml")


@router.post("/api/v1/telephony/twilio/status")
async def twilio_status_callback(
    request: Request,
) -> dict[str, str]:
    """Twilio status callback webhook tracking call lifecycle events."""
    body_bytes = await request.body()
    form_dict = dict(parse_qsl(body_bytes.decode("utf-8")))

    call_sid = form_dict.get("CallSid", "")
    call_status = form_dict.get("CallStatus", "")
    call_duration_str = form_dict.get("CallDuration")

    logger.info(f"📊 [STATUS CALLBACK] CallSid={call_sid}, status={call_status}, duration={call_duration_str}s")

    if call_sid:
        session_factory = get_async_session_factory()
        async with session_factory() as session:
            stmt = select(Call).where(Call.provider_call_sid == call_sid)
            call = (await session.execute(stmt)).scalar_one_or_none()
            if call:
                await set_current_org_id(session, call.org_id)
                call.status = call_status
                if call_duration_str and call_duration_str.isdigit():
                    call.duration_seconds = int(call_duration_str)
                call.ended_at = datetime.now(UTC)
                await session.commit()

    return {"status": "ok"}


@router.post("/api/v1/telephony/twilio/stream-status", status_code=204)
async def twilio_stream_status_callback(
    request: Request,
    x_twilio_signature: Optional[str] = Header(None, alias="X-Twilio-Signature"),
) -> Response:
    """
    Twilio Media Stream status callback webhook tracking stream lifecycle & errors.
    Expects fields like StreamEvent, StreamError, StreamSid, CallSid.
    """
    body_bytes = await request.body()
    form_dict = dict(parse_qsl(body_bytes.decode("utf-8")))

    # Verify Twilio Signature against the exact requested URL
    sig_str = x_twilio_signature if isinstance(x_twilio_signature, str) else ""
    if settings.TWILIO_AUTH_TOKEN:
        public_url = settings.PUBLIC_BASE_URL.rstrip("/") + request.url.path
        is_valid = twilio_provider.verify_webhook_signature(
            url=public_url,
            post_params=form_dict,
            signature=sig_str,
            auth_token=settings.TWILIO_AUTH_TOKEN,
        )
        if not is_valid and settings.ENVIRONMENT != "development":
            logger.warning("❌ [SIGNATURE FAILED] Invalid Twilio webhook signature on stream-status")
            raise HTTPException(status_code=403, detail="Invalid request signature")

    # Safe log of form fields without any credentials
    safe_fields = {
        k: v
        for k, v in form_dict.items()
        if "token" not in k.lower() and "secret" not in k.lower() and "auth" not in k.lower()
    }
    logger.info(f"📊 [STREAM STATUS] {safe_fields}")

    return Response(status_code=204)


@router.websocket("/ws/telephony/twilio")
async def twilio_media_stream_websocket(websocket: WebSocket) -> None:
    """
    Twilio Media Streams bidirectional audio WebSocket endpoint.
    Streams 8 kHz mu-law audio frames and handles barge-in interruption.
    """
    client_info = f"{websocket.client.host}:{websocket.client.port}" if websocket.client else "unknown"
    logger.info(f"🌐 [WS HANDSHAKE] Incoming WebSocket connection attempt from {client_info}")
    await websocket.accept()
    logger.info(f"✅ [WS CONNECTED] WebSocket connection accepted from {client_info}")

    pipeline: Optional[TelephonyVoicePipeline] = None
    session_factory = get_async_session_factory()

    try:
        while True:
            raw_msg = await websocket.receive_text()
            msg = twilio_provider.parse_stream_message(raw_msg)
            event_type = msg.get("event")

            if event_type == "connected":
                logger.info(f"Twilio stream connected: protocol={msg.get('protocol')}, version={msg.get('version')}")

            elif event_type == "start":
                start_data = msg.get("start", {})
                stream_sid = start_data.get("streamSid") or msg.get("streamSid", "")
                custom_params = start_data.get("customParameters", {})

                token = custom_params.get("token", "")
                call_id_param = custom_params.get("call_id", "")
                agent_id_param = custom_params.get("agent_id", "")

                logger.info(
                    f"📥 [WS START RECEIVED] Twilio 'start' event: "
                    f"streamSid={stream_sid}, call_id={call_id_param}, agent_id={agent_id_param}"
                )

                # 1. Validate Signed Short-Lived Token
                is_valid, token_call_id, token_agent_id, err_reason = verify_stream_token(
                    token=token,
                    secret_key=settings.SECRET_KEY,
                )
                if not is_valid:
                    logger.warning(f"❌ [WS TOKEN REJECTED] Unauthorized stream handshake: reason={err_reason}")
                    await websocket.close(code=1008)
                    return

                logger.info(f"🔑 [WS TOKEN VALID] Stream token verified for call_id={token_call_id}")

                call_id = uuid.UUID(token_call_id or call_id_param)
                agent_id = uuid.UUID(token_agent_id or agent_id_param)

                # 2. Fetch Agent and Call configurations from DB
                async with session_factory() as session:
                    stmt = select(Call).where(Call.id == call_id)
                    res = await session.execute(stmt)
                    call = res.scalar_one_or_none()
                    if not call:
                        logger.error(f"❌ [WS START FAILED] Call record {call_id} not found in DB")
                        await websocket.close(code=1008)
                        return

                    await set_current_org_id(session, call.org_id)

                    stmt_agent = (
                        select(Agent, AgentVersion)
                        .join(AgentVersion, Agent.active_version_id == AgentVersion.id)
                        .where(Agent.id == agent_id)
                    )
                    res_agent = await session.execute(stmt_agent)
                    agent_row = res_agent.first()
                    if not agent_row:
                        logger.error(f"❌ [WS START FAILED] Agent {agent_id} not found in DB")
                        await websocket.close(code=1008)
                        return

                    agent, agent_version = agent_row

                # 3. Select Providers (Mock vs Live)
                use_mock = settings.USE_MOCK_PROVIDERS or not settings.SARVAM_API_KEY
                stt: MockSTTProvider | SarvamSTTProvider
                llm: MockLLMProvider | SarvamLLMProvider
                tts: MockTTSProvider | SarvamTTSProvider

                if use_mock:
                    logger.info("Initializing Telephony Voice Pipeline with MOCK providers.")
                    stt = MockSTTProvider(response_text="నాకు సహాయం కావాలి.")
                    llm = MockLLMProvider(response_text="నమస్కారం! నేను మీకు సహాయం చేయడానికి ఇక్కడ ఉన్నాను.")
                    tts = MockTTSProvider(sample_rate=8000)
                else:
                    logger.info(f"Initializing Telephony Voice Pipeline with LIVE Sarvam AI ({agent_version.primary_language}).")
                    stt = SarvamSTTProvider(api_key=settings.SARVAM_API_KEY, model=SARVAM_STT_STREAMING_MODEL)
                    llm = SarvamLLMProvider(api_key=settings.SARVAM_API_KEY, model=SARVAM_LLM_MODEL)
                    tts = SarvamTTSProvider(api_key=settings.SARVAM_API_KEY, model=SARVAM_TTS_MODEL)

                # 4. Initialize and start pipeline
                pipeline = TelephonyVoicePipeline(
                    call_id=call.id,
                    agent_id=agent.id,
                    org_id=call.org_id,
                    stream_sid=stream_sid,
                    stt=stt,
                    llm=llm,
                    tts=tts,
                    send_ws_message=websocket.send_text,
                    system_prompt=agent_version.system_prompt,
                    first_message=agent_version.first_message,
                    language_code=agent_version.primary_language,
                    speaker=agent_version.tts_config.get("speaker", "kavitha"),
                    max_call_seconds=agent_version.max_call_seconds,
                    silence_timeout_seconds=agent_version.silence_timeout_seconds,
                )
                logger.info(f"🚀 [STREAM STARTED] Twilio Media Stream connected: streamSid={stream_sid}, call_id={call.id}")
                await pipeline.start()

            elif event_type == "media":
                payload = msg.get("media", {}).get("payload", "")
                if pipeline and payload:
                    await pipeline.handle_inbound_media(payload)

            elif event_type == "mark":
                mark_name = msg.get("mark", {}).get("name", "")
                if pipeline and mark_name:
                    await pipeline.handle_mark(mark_name)

            elif event_type == "stop":
                logger.info(f"⏹️ [STREAM STOP] Twilio stream stop event received: streamSid={stream_sid}")
                if pipeline:
                    await pipeline.end_call(reason="caller_hangup")
                break

    except WebSocketDisconnect:
        logger.info("Twilio WebSocket client disconnected.")
        if pipeline:
            await pipeline.end_call(reason="caller_hangup")
    except Exception as e:
        logger.error(f"Unhandled error in Twilio WebSocket handler: {e}", exc_info=True)
        if pipeline:
            await pipeline.end_call(reason="error")
    finally:
        logger.info("Twilio Media Streams WebSocket closed.")
