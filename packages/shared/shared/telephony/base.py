import hashlib
import hmac
import time
import uuid
from typing import Any, Protocol


def create_stream_token(
    call_id: uuid.UUID | str,
    agent_id: uuid.UUID | str,
    secret_key: str,
    ttl_seconds: int = 300,
) -> str:
    """
    Creates a tamper-proof, short-lived signed token for WebSocket connection authentication.
    Format: {call_id}:{agent_id}:{expires_at}:{hmac_sha256_hex}
    """
    expires_at = int(time.time()) + ttl_seconds
    payload = f"{str(call_id)}:{str(agent_id)}:{expires_at}"
    sig = hmac.new(
        secret_key.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{payload}:{sig}"


def verify_stream_token(
    token: str,
    secret_key: str,
) -> tuple[bool, str, str, str]:
    """
    Validates a short-lived token using constant-time HMAC comparison.
    Returns:
        (is_valid, call_id, agent_id, error_reason)
    """
    parts = token.split(":")
    if len(parts) != 4:
        return False, "", "", "Invalid token format"

    call_id, agent_id, expires_at_str, sig = parts
    try:
        expires_at = int(expires_at_str)
    except ValueError:
        return False, "", "", "Invalid timestamp in token"

    if time.time() > expires_at:
        return False, call_id, agent_id, "Token has expired"

    payload = f"{call_id}:{agent_id}:{expires_at_str}"
    expected_sig = hmac.new(
        secret_key.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(sig, expected_sig):
        return False, call_id, agent_id, "Invalid signature"

    return True, call_id, agent_id, ""


class TelephonyProvider(Protocol):
    """Abstract interface for telephony providers (Twilio, Plivo, Exotel)."""

    def generate_stream_twiml(
        self,
        stream_url: str,
        call_id: uuid.UUID | str,
        agent_id: uuid.UUID | str,
        token: str,
        status_callback_url: str | None = None,
        stream_status_callback_url: str | None = None,
    ) -> str: ...

    def verify_webhook_signature(
        self,
        url: str,
        post_params: dict[str, str],
        signature: str,
        auth_token: str,
    ) -> bool: ...

    def format_media_chunk(
        self,
        stream_sid: str,
        payload_base64: str,
    ) -> str: ...

    def format_clear_message(
        self,
        stream_sid: str,
    ) -> str: ...

    def format_mark_message(
        self,
        stream_sid: str,
        name: str,
    ) -> str: ...

    def parse_stream_message(
        self,
        msg_str: str,
    ) -> dict[str, Any]: ...
