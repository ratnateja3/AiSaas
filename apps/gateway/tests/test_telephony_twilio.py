import base64
import hashlib
import hmac
import json
import uuid

from shared.telephony import (
    TwilioTelephonyProvider,
    create_stream_token,
    verify_stream_token,
)


def test_token_creation_and_verification():
    call_id = str(uuid.uuid4())
    agent_id = str(uuid.uuid4())
    secret = "test-secret-key-12345"

    token = create_stream_token(call_id, agent_id, secret, ttl_seconds=60)
    is_valid, c_id, a_id, err = verify_stream_token(token, secret)

    assert is_valid is True
    assert c_id == call_id
    assert a_id == agent_id
    assert err == ""


def test_token_expiration():
    call_id = str(uuid.uuid4())
    agent_id = str(uuid.uuid4())
    secret = "test-secret-key-12345"

    # Token with ttl=-10 (already expired)
    token = create_stream_token(call_id, agent_id, secret, ttl_seconds=-10)
    is_valid, _, _, err = verify_stream_token(token, secret)

    assert is_valid is False
    assert "expired" in err.lower()


def test_token_tampering():
    call_id = str(uuid.uuid4())
    agent_id = str(uuid.uuid4())
    secret = "test-secret-key-12345"

    token = create_stream_token(call_id, agent_id, secret, ttl_seconds=60)
    tampered = token[:-4] + "ffff"

    is_valid, _, _, err = verify_stream_token(tampered, secret)
    assert is_valid is False
    assert "invalid signature" in err.lower()


def test_twiml_generation():
    provider = TwilioTelephonyProvider()
    call_id = str(uuid.uuid4())
    agent_id = str(uuid.uuid4())
    token = "sample_token"

    twiml = provider.generate_stream_twiml(
        stream_url="wss://example.com/ws/telephony/twilio",
        call_id=call_id,
        agent_id=agent_id,
        token=token,
    )

    assert "<Response>" in twiml
    assert "<Connect>" in twiml
    assert '<Stream url="wss://example.com/ws/telephony/twilio">' in twiml
    assert f'<Parameter name="token" value="{token}"/>' in twiml
    assert f'<Parameter name="call_id" value="{call_id}"/>' in twiml
    assert f'<Parameter name="agent_id" value="{agent_id}"/>' in twiml


def test_twilio_webhook_signature():
    provider = TwilioTelephonyProvider()
    auth_token = "12345auth"
    url = "https://mycompany.com/api/v1/telephony/twilio/incoming"
    params = {
        "CallSid": "CA12345",
        "From": "+919876543210",
        "To": "+1234567890",
    }

    # Generate expected Twilio signature
    s = url + "CallSidCA12345" + "From+919876543210" + "To+1234567890"
    expected_sig = base64.b64encode(
        hmac.new(auth_token.encode("utf-8"), s.encode("utf-8"), hashlib.sha1).digest()
    ).decode("utf-8")

    assert provider.verify_webhook_signature(url, params, expected_sig, auth_token) is True
    assert provider.verify_webhook_signature(url, params, "wrong_sig", auth_token) is False


def test_twilio_message_formatting():
    provider = TwilioTelephonyProvider()
    stream_sid = "MZ12345"

    clear_msg = provider.format_clear_message(stream_sid)
    parsed_clear = json.loads(clear_msg)
    assert parsed_clear["event"] == "clear"
    assert parsed_clear["streamSid"] == stream_sid

    media_msg = provider.format_media_chunk(stream_sid, "AAAA")
    parsed_media = json.loads(media_msg)
    assert parsed_media["event"] == "media"
    assert parsed_media["media"]["payload"] == "AAAA"

    mark_msg = provider.format_mark_message(stream_sid, "mark_1")
    parsed_mark = json.loads(mark_msg)
    assert parsed_mark["event"] == "mark"
    assert parsed_mark["mark"]["name"] == "mark_1"
