import asyncio
import base64
import json
import uuid
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import urlencode

from fastapi import WebSocketDisconnect
from starlette.requests import Request

from api.config import get_settings
from api.routes.telephony import (
    twilio_incoming_call,
    twilio_media_stream_websocket,
    twilio_provider,
    twilio_status_callback,
    twilio_stream_status_callback,
)
from shared.audio_codecs import mulaw_encode
from shared.models.agents import Agent, AgentVersion
from shared.models.calls import Call
from shared.telephony import create_stream_token

settings = get_settings()


def _make_mock_request(data: dict[str, str], path: str = "/") -> Request:
    req = Request({"type": "http", "method": "POST", "path": path, "headers": []})
    req._body = urlencode(data).encode("utf-8")
    return req


def test_twilio_incoming_webhook(monkeypatch):
    """Verify that inbound webhook returns valid TwiML directing caller to stream."""
    async def _run():
        monkeypatch.setenv("TWILIO_SAY_TEST", "false")
        monkeypatch.setenv("TWILIO_STREAM_TEST", "false")
        monkeypatch.setenv("TWILIO_STREAM_TEST_URL", "")
        org_id = uuid.uuid4()
        agent_id = uuid.uuid4()
        version_id = uuid.uuid4()

        mock_agent = Agent(id=agent_id, org_id=org_id, name="Telugu Agent", status="active")
        mock_version = AgentVersion(
            id=version_id,
            agent_id=agent_id,
            version=1,
            system_prompt="Test prompt",
            primary_language="te-IN",
        )

        mock_result = MagicMock()
        mock_result.first.return_value = (mock_agent, mock_version)
        mock_result.scalar_one_or_none.return_value = None

        mock_session = AsyncMock()
        mock_session.add = MagicMock()
        mock_session.execute.return_value = mock_result

        @asynccontextmanager
        async def mock_ctx():
            yield mock_session

        data = {
            "CallSid": "CA12345678",
            "From": "+919876543210",
            "To": "+918001234567",
            "CallStatus": "ringing",
        }
        req = _make_mock_request(data, path="/api/v1/telephony/twilio/incoming")
        public_url = settings.PUBLIC_BASE_URL.rstrip("/") + "/api/v1/telephony/twilio/incoming"
        sig = twilio_provider.compute_signature(public_url, data, settings.TWILIO_AUTH_TOKEN)

        with patch("api.routes.telephony.get_async_session_factory", return_value=mock_ctx):
            with patch("shared.database.get_async_session_factory", return_value=mock_ctx):
                with patch("api.routes.telephony.set_current_org_id", new_callable=AsyncMock):
                    with patch("shared.database.set_current_org_id", new_callable=AsyncMock):
                        response = await twilio_incoming_call(request=req, x_twilio_signature=sig)

                assert response.status_code == 200
                assert response.media_type == "application/xml"
                body = response.body.decode("utf-8")
                assert "<Response>" in body
                assert "<Connect" in body
                assert "<Stream" in body
                assert "statusCallback=" in body
                assert 'statusCallbackMethod="POST"' in body
                assert 'name="token"' in body
                assert 'name="call_id"' in body
                assert 'name="agent_id"' in body

    asyncio.run(_run())


def test_twilio_incoming_say_test(monkeypatch, caplog):
    """Verify that TWILIO_SAY_TEST returns say-only TwiML, verifies signature, and skips Call row creation."""
    import logging

    async def _run():
        monkeypatch.setenv("TWILIO_SAY_TEST", "true")
        monkeypatch.setenv("TWILIO_STREAM_TEST", "false")
        monkeypatch.setenv("TWILIO_STREAM_TEST_URL", "")

        data = {
            "CallSid": "CA98765432",
            "From": "+919876543210",
            "To": "+918001234567",
            "CallStatus": "ringing",
        }
        req = _make_mock_request(data, path="/api/v1/telephony/twilio/incoming")
        public_url = settings.PUBLIC_BASE_URL.rstrip("/") + "/api/v1/telephony/twilio/incoming"
        sig = twilio_provider.compute_signature(public_url, data, settings.TWILIO_AUTH_TOKEN)

        mock_session_factory = MagicMock()

        with caplog.at_level(logging.INFO):
            with patch("api.routes.telephony.get_async_session_factory", mock_session_factory):
                response = await twilio_incoming_call(request=req, x_twilio_signature=sig)

        assert response.status_code == 200
        assert response.media_type == "application/xml"
        body = response.body.decode("utf-8")
        expected_twiml = (
            "<Response>"
            "<Say>Hello, this is a test from the server.</Say>"
            '<Pause length="2"/>'
            "<Say>The test is working. Goodbye.</Say>"
            "</Response>"
        )
        assert body == expected_twiml

        # Verify no database session factory was touched (no Call row created)
        mock_session_factory.assert_not_called()

        # Verify log message
        assert "[SAY TEST] returned say-only TwiML" in caplog.text

    asyncio.run(_run())


def test_twilio_incoming_stream_test(monkeypatch, caplog):
    """Verify that TWILIO_STREAM_TEST returns minimal TwiML with no action and no Parameter elements."""
    import logging
    from urllib.parse import urlparse

    async def _run():
        monkeypatch.setenv("TWILIO_STREAM_TEST", "true")
        monkeypatch.setenv("TWILIO_SAY_TEST", "false")
        monkeypatch.setenv("TWILIO_STREAM_TEST_URL", "")

        data = {
            "CallSid": "CA11223344",
            "From": "+919876543210",
            "To": "+918001234567",
            "CallStatus": "ringing",
        }
        req = _make_mock_request(data, path="/api/v1/telephony/twilio/incoming")
        public_url = settings.PUBLIC_BASE_URL.rstrip("/") + "/api/v1/telephony/twilio/incoming"
        sig = twilio_provider.compute_signature(public_url, data, settings.TWILIO_AUTH_TOKEN)

        public_host = (
            urlparse(settings.PUBLIC_BASE_URL).netloc
            or settings.PUBLIC_BASE_URL.replace("https://", "").replace("http://", "").rstrip("/")
        )
        stream_status_callback_url = f"{settings.PUBLIC_BASE_URL.rstrip('/')}/api/v1/telephony/twilio/stream-status"
        expected_twiml = (
            f'<Response><Connect><Stream url="wss://{public_host}/ws/telephony/twilio" '
            f'statusCallback="{stream_status_callback_url}" statusCallbackMethod="POST"/></Connect></Response>'
        )

        mock_session_factory = MagicMock()

        with caplog.at_level(logging.INFO):
            with patch("api.routes.telephony.get_async_session_factory", mock_session_factory):
                response = await twilio_incoming_call(request=req, x_twilio_signature=sig)

        assert response.status_code == 200
        assert response.media_type == "application/xml"
        body = response.body.decode("utf-8")
        assert body == expected_twiml
        assert "action=" not in body
        assert "<Parameter" not in body

        # Verify no database session factory was touched
        mock_session_factory.assert_not_called()

        # Verify stream test log
        assert f"[STREAM TEST] stream url host={public_host}" in caplog.text

    asyncio.run(_run())


def test_twilio_incoming_stream_test_custom_url(monkeypatch, caplog):
    """Verify that TWILIO_STREAM_TEST_URL returns TwiML with the custom URL and no statusCallback."""
    import logging

    async def _run():
        custom_url = "wss://echo.websocket.org"
        monkeypatch.setenv("TWILIO_STREAM_TEST_URL", custom_url)
        monkeypatch.setenv("TWILIO_STREAM_TEST", "false")
        monkeypatch.setenv("TWILIO_SAY_TEST", "false")

        data = {
            "CallSid": "CA99887766",
            "From": "+919876543210",
            "To": "+918001234567",
            "CallStatus": "ringing",
        }
        req = _make_mock_request(data, path="/api/v1/telephony/twilio/incoming")
        public_url = settings.PUBLIC_BASE_URL.rstrip("/") + "/api/v1/telephony/twilio/incoming"
        sig = twilio_provider.compute_signature(public_url, data, settings.TWILIO_AUTH_TOKEN)

        expected_twiml = f'<Response><Connect><Stream url="{custom_url}"/></Connect></Response>'
        mock_session_factory = MagicMock()

        with caplog.at_level(logging.INFO):
            with patch("api.routes.telephony.get_async_session_factory", mock_session_factory):
                response = await twilio_incoming_call(request=req, x_twilio_signature=sig)

        assert response.status_code == 200
        assert response.media_type == "application/xml"
        body = response.body.decode("utf-8")
        assert body == expected_twiml
        assert "action=" not in body
        assert "statusCallback=" not in body
        assert "<Parameter" not in body

        # Verify no database session factory was touched
        mock_session_factory.assert_not_called()

        # Verify stream test log
        assert f"[STREAM TEST] stream url host={custom_url}" in caplog.text

    asyncio.run(_run())


def test_twilio_stream_test_url_disabled_in_production(monkeypatch):
    """Verify that TWILIO_STREAM_TEST_URL is ignored when ENVIRONMENT != 'development'."""
    from api.routes.telephony import get_twilio_stream_test_url

    monkeypatch.setenv("TWILIO_STREAM_TEST_URL", "wss://echo.websocket.org")
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    url = get_twilio_stream_test_url()
    assert url == ""


def test_twilio_stream_status_callback(caplog):
    """Verify Twilio stream-status callback verifies signature, logs fields, and returns 204."""
    import logging

    async def _run():
        data = {
            "CallSid": "CA12345678",
            "StreamSid": "MZ87654321",
            "StreamEvent": "stream-error",
            "StreamError": "31920",
        }
        req = _make_mock_request(data, path="/api/v1/telephony/twilio/stream-status")
        public_url = settings.PUBLIC_BASE_URL.rstrip("/") + "/api/v1/telephony/twilio/stream-status"
        sig = twilio_provider.compute_signature(public_url, data, settings.TWILIO_AUTH_TOKEN)

        with caplog.at_level(logging.INFO):
            response = await twilio_stream_status_callback(request=req, x_twilio_signature=sig)

        assert response.status_code == 204
        assert "[STREAM STATUS]" in caplog.text
        assert "'StreamError': '31920'" in caplog.text
        assert "'StreamSid': 'MZ87654321'" in caplog.text

    asyncio.run(_run())


def test_twilio_status_callback():
    """Verify Twilio status callback webhook responds with status ok."""
    async def _run():
        req = _make_mock_request(
            {
                "CallSid": "CA12345678",
                "CallStatus": "completed",
                "CallDuration": "45",
            },
            path="/api/v1/telephony/twilio/status",
        )
        response = await twilio_status_callback(request=req)
        assert response == {"status": "ok"}

    asyncio.run(_run())


def test_websocket_rejects_invalid_token():
    """Verify WebSocket immediately closes with code 1008 if security token is invalid."""
    async def _run():
        mock_ws = AsyncMock()
        mock_ws.receive_text.return_value = json.dumps(
            {
                "event": "start",
                "streamSid": "MZ_BAD_TOKEN",
                "start": {
                    "streamSid": "MZ_BAD_TOKEN",
                    "customParameters": {
                        "token": "invalid:token:format",
                    },
                },
            }
        )

        await twilio_media_stream_websocket(mock_ws)
        mock_ws.close.assert_awaited_once_with(code=1008)

    asyncio.run(_run())


def test_websocket_mock_call_flow():
    """Verify end-to-end WebSocket stream handshake, greeting generation, caller audio, and stop."""
    async def _run():
        call_id = uuid.uuid4()
        agent_id = uuid.uuid4()
        org_id = uuid.uuid4()
        version_id = uuid.uuid4()
        stream_sid = "MZ_TEST_123"

        valid_token = create_stream_token(call_id, agent_id, settings.SECRET_KEY, ttl_seconds=300)

        mock_agent = Agent(id=agent_id, org_id=org_id, name="Telugu Agent", status="active")
        mock_version = AgentVersion(
            id=version_id,
            agent_id=agent_id,
            version=1,
            system_prompt="Test prompt",
            first_message="నమస్కారం! నేను మీకు ఎలా సహాయపడగలను?",
            primary_language="te-IN",
            tts_config={"speaker": "kavitha"},
            max_call_seconds=180,
            silence_timeout_seconds=15,
        )
        mock_call = Call(
            id=call_id,
            org_id=org_id,
            agent_id=agent_id,
            agent_version_id=version_id,
            direction="inbound",
            from_number="+919876543210",
            to_number="+918001234567",
            status="ringing",
        )

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_call
        mock_result.first.return_value = (mock_agent, mock_version)

        mock_session = AsyncMock()
        mock_session.add = MagicMock()
        mock_session.execute.return_value = mock_result

        @asynccontextmanager
        async def mock_ctx():
            yield mock_session

        dummy_pcm = bytes([0] * 320)
        b64_payload = base64.b64encode(mulaw_encode(dummy_pcm)).decode("utf-8")

        # Sequence of incoming messages from client
        messages = [
            json.dumps({"event": "connected", "protocol": "Call", "version": "1.0.0"}),
            json.dumps(
                {
                    "event": "start",
                    "streamSid": stream_sid,
                    "start": {
                        "streamSid": stream_sid,
                        "customParameters": {
                            "token": valid_token,
                            "call_id": str(call_id),
                            "agent_id": str(agent_id),
                        },
                    },
                }
            ),
            json.dumps(
                {
                    "event": "media",
                    "streamSid": stream_sid,
                    "media": {"payload": b64_payload},
                }
            ),
            json.dumps(
                {
                    "event": "mark",
                    "streamSid": stream_sid,
                    "mark": {"name": "m_0_0"},
                }
            ),
            json.dumps(
                {
                    "event": "stop",
                    "streamSid": stream_sid,
                }
            ),
        ]

        msg_queue = list(messages)

        async def mock_receive():
            if not msg_queue:
                raise WebSocketDisconnect()
            msg = msg_queue.pop(0)
            parsed = json.loads(msg)
            if parsed.get("event") == "stop":
                # Give background greeting task time to complete all audio chunks and emit mark
                await asyncio.sleep(0.35)
            elif parsed.get("event") in ("media", "mark"):
                await asyncio.sleep(0.05)
            return msg

        mock_ws = AsyncMock()
        mock_ws.receive_text.side_effect = mock_receive

        with patch.object(settings, "USE_MOCK_PROVIDERS", True):
            with patch("api.routes.telephony.get_async_session_factory", return_value=mock_ctx):
                with patch("shared.database.get_async_session_factory", return_value=mock_ctx):
                    with patch("apps.gateway.providers.telephony_pipeline.get_async_session_factory", return_value=mock_ctx):
                        with patch("shared.database.set_current_org_id", new_callable=AsyncMock):
                            await twilio_media_stream_websocket(mock_ws)

        # Verify accept was called
        mock_ws.accept.assert_awaited_once()

        # Verify that media frames were sent to caller
        sent_calls = mock_ws.send_text.call_args_list
        sent_events = [json.loads(call.args[0]).get("event") for call in sent_calls]
        assert "media" in sent_events
        assert "mark" in sent_events

    asyncio.run(_run())
