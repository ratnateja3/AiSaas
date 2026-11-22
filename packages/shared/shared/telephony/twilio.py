import base64
import hashlib
import hmac
import json
import logging
import uuid
from typing import Any
from xml.sax.saxutils import escape

logger = logging.getLogger("shared.telephony.twilio")


class TwilioTelephonyProvider:
    """Twilio Media Streams telephony adapter."""

    def generate_stream_twiml(
        self,
        stream_url: str,
        call_id: uuid.UUID | str,
        agent_id: uuid.UUID | str,
        token: str,
        status_callback_url: str | None = None,
        stream_status_callback_url: str | None = None,
    ) -> str:
        """
        Generates standard TwiML with <Connect><Stream> directing Twilio to our WebSocket endpoint.
        Custom parameters include the signed short-lived stream token, call_id, and agent_id.
        """
        esc_url = escape(stream_url)
        esc_token = escape(str(token))
        esc_call_id = escape(str(call_id))
        esc_agent_id = escape(str(agent_id))
        action_attr = f' action="{escape(status_callback_url)}" method="POST"' if status_callback_url else ""
        stream_status_attr = (
            f' statusCallback="{escape(stream_status_callback_url)}" statusCallbackMethod="POST"'
            if stream_status_callback_url
            else ""
        )

        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            "<Response>\n"
            f"  <Connect{action_attr}>\n"
            f'    <Stream url="{esc_url}"{stream_status_attr}>\n'
            f'      <Parameter name="token" value="{esc_token}"/>\n'
            f'      <Parameter name="call_id" value="{esc_call_id}"/>\n'
            f'      <Parameter name="agent_id" value="{esc_agent_id}"/>\n'
            "    </Stream>\n"
            "  </Connect>\n"
            "</Response>"
        )

    def compute_signature(
        self,
        url: str,
        post_params: dict[str, str],
        auth_token: str,
    ) -> str:
        """
        Computes Twilio's X-Twilio-Signature header using HMAC-SHA1.
        Matches Twilio signature specification:
        URL + sorted parameter key-value pairs concatenated, signed with AuthToken.
        """
        s = url
        for key in sorted(post_params.keys()):
            s += f"{key}{post_params[key]}"

        return base64.b64encode(
            hmac.new(
                auth_token.encode("utf-8"),
                s.encode("utf-8"),
                hashlib.sha1,
            ).digest()
        ).decode("utf-8")

    def verify_webhook_signature(
        self,
        url: str,
        post_params: dict[str, str],
        signature: str,
        auth_token: str,
    ) -> bool:
        """
        Validates Twilio's X-Twilio-Signature header using HMAC-SHA1 constant-time comparison.
        """
        if not signature or not auth_token:
            return False

        computed = self.compute_signature(url, post_params, auth_token)
        return hmac.compare_digest(computed, signature)

    def format_media_chunk(
        self,
        stream_sid: str,
        payload_base64: str,
    ) -> str:
        """Formats outbound 8kHz mu-law audio chunk for Twilio Media Streams."""
        return json.dumps(
            {
                "event": "media",
                "streamSid": stream_sid,
                "media": {
                    "payload": payload_base64,
                },
            }
        )

    def format_clear_message(
        self,
        stream_sid: str,
    ) -> str:
        """
        Formats Twilio 'clear' message to flush all queued/buffered edge playback audio.
        Essential for instantaneous barge-in interruption.
        """
        return json.dumps(
            {
                "event": "clear",
                "streamSid": stream_sid,
            }
        )

    def format_mark_message(
        self,
        stream_sid: str,
        name: str,
    ) -> str:
        """Formats a 'mark' message allowing Twilio to report back when audio finishes playing."""
        return json.dumps(
            {
                "event": "mark",
                "streamSid": stream_sid,
                "mark": {
                    "name": name,
                },
            }
        )

    def parse_stream_message(
        self,
        msg_str: str,
    ) -> dict[str, Any]:
        """Parses inbound JSON frame from Twilio WebSocket."""
        try:
            data = json.loads(msg_str)
            if isinstance(data, dict):
                return data
            return {}
        except Exception as err:
            logger.warning(f"Failed to parse Twilio message: {err}")
            return {}
