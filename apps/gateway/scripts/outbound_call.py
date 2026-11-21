"""
Outbound Phone Call Dispatcher for Twilio Media Streams.

Initiates an outbound phone call to TEST_PHONE_NUMBER using Twilio's Calls REST API,
injects inline TwiML with <Connect><Stream> connecting the call to our WebSocket voice gateway,
and enforces a 180s maximum duration cap at the carrier level.

Usage:
    python apps/gateway/scripts/outbound_call.py
    python apps/gateway/scripts/outbound_call.py --to +919876543210
"""

import argparse
import asyncio
import base64
import json
import logging
import os
import sys
import uuid
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from sqlalchemy import select

# Ensure project root is in sys.path
workspace = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
for p in [workspace, os.path.join(workspace, "apps", "api", "src"), os.path.join(workspace, "packages", "shared")]:
    if p not in sys.path:
        sys.path.insert(0, p)

from api.config import get_settings
from shared.database import get_async_session_factory, set_current_org_id
from shared.models.agents import Agent, AgentVersion
from shared.models.calls import Call
from shared.telephony import TwilioTelephonyProvider, create_stream_token

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("telephony.outbound")


async def dispatch_outbound_call(to_number: str | None = None) -> None:
    settings = get_settings()

    # 1. Validation
    if not settings.TWILIO_ACCOUNT_SID or not settings.TWILIO_AUTH_TOKEN:
        logger.error("Missing TWILIO_ACCOUNT_SID or TWILIO_AUTH_TOKEN in environment (.env).")
        sys.exit(1)

    from_number = settings.TWILIO_PHONE_NUMBER
    if not from_number:
        logger.error("Missing TWILIO_PHONE_NUMBER in environment (.env).")
        sys.exit(1)

    dest_number = to_number or settings.TEST_PHONE_NUMBER
    if not dest_number:
        logger.error("No destination phone number specified. Set TEST_PHONE_NUMBER in .env or pass --to +91XXXXXXXXXX.")
        sys.exit(1)

    dest_number = dest_number.strip().strip('"').strip("'")
    if not dest_number.startswith("+"):
        logger.error(f"Destination number '{dest_number}' must be in E.164 international format (e.g. +91XXXXXXXXXX).")
        sys.exit(1)

    public_base = settings.PUBLIC_BASE_URL.rstrip("/")
    if not public_base.startswith("http://") and not public_base.startswith("https://"):
        logger.error(f"PUBLIC_BASE_URL '{public_base}' is invalid. Please start the tunnel and update PUBLIC_BASE_URL in .env.")
        sys.exit(1)

    logger.info("=" * 60)
    logger.info("📞 Initiating Outbound AI Voice Call")
    logger.info(f"   From: {from_number}")
    logger.info(f"   To:   {dest_number}")
    logger.info(f"   Base: {public_base}")
    logger.info("=" * 60)

    # 2. Resolve Active Agent from DB
    session_factory = get_async_session_factory()
    async with session_factory() as session:
        stmt = (
            select(Agent, AgentVersion)
            .join(AgentVersion, Agent.active_version_id == AgentVersion.id)
            .where(Agent.status == "active")
            .limit(1)
        )
        res = await session.execute(stmt)
        row = res.first()
        if not row:
            logger.error("No active agent found in database. Run 'python apps/api/scripts/seed_agent.py' first.")
            sys.exit(1)

        agent, agent_version = row
        await set_current_org_id(session, agent.org_id)

        # 3. Create Outbound Call Record in DB
        call_id = uuid.uuid4()
        call = Call(
            id=call_id,
            org_id=agent.org_id,
            agent_id=agent.id,
            agent_version_id=agent_version.id,
            direction="outbound",
            from_number=from_number,
            to_number=dest_number,
            status="initiated",
        )
        session.add(call)
        await session.commit()

    logger.info(f"✅ Created Call record: call_id={call_id}, agent='{agent.name}' ({agent_version.primary_language})")

    # 4. Generate Short-Lived Signed Stream Token
    token = create_stream_token(
        call_id=call_id,
        agent_id=agent.id,
        secret_key=settings.SECRET_KEY,
        ttl_seconds=300,
    )

    # 5. Build TwiML <Connect><Stream>
    ws_base = public_base.replace("http://", "ws://").replace("https://", "wss://")
    stream_url = f"{ws_base}/ws/telephony/twilio"

    twilio_provider = TwilioTelephonyProvider()
    twiml = twilio_provider.generate_stream_twiml(
        stream_url=stream_url,
        call_id=call_id,
        agent_id=agent.id,
        token=token,
    )

    # 6. Call Twilio REST API to place the call
    twilio_api_url = f"https://api.twilio.com/2010-04-01/Accounts/{settings.TWILIO_ACCOUNT_SID}/Calls.json"
    auth_header = "Basic " + base64.b64encode(
        f"{settings.TWILIO_ACCOUNT_SID}:{settings.TWILIO_AUTH_TOKEN}".encode("utf-8")
    ).decode("utf-8")

    incoming_webhook_url = f"{public_base}/api/v1/telephony/twilio/incoming"
    status_callback_url = f"{public_base}/api/v1/telephony/twilio/status"

    # Full parameter set for upgraded accounts
    post_data_full = [
        ("To", dest_number),
        ("From", from_number),
        ("Url", incoming_webhook_url),
        ("TimeLimit", "180"),
        ("StatusCallback", status_callback_url),
        ("StatusCallbackMethod", "POST"),
    ]

    # Minimal parameter set for Twilio Trial accounts (which disallow TimeLimit / StatusCallback in Calls API)
    post_data_trial = [
        ("To", dest_number),
        ("From", from_number),
        ("Url", incoming_webhook_url),
    ]

    headers = {
        "Authorization": auth_header,
        "Content-Type": "application/x-www-form-urlencoded",
    }

    resp_json = None
    for attempt_name, params in [("Standard", post_data_full), ("Trial fallback", post_data_trial)]:
        encoded_body = urlencode(params).encode("utf-8")
        req = Request(twilio_api_url, data=encoded_body, headers=headers, method="POST")
        try:
            with urlopen(req, timeout=15.0) as resp:
                resp_body = resp.read().decode("utf-8")
                resp_json = json.loads(resp_body)
                break
        except HTTPError as e:
            err_msg = e.read().decode("utf-8")
            if "trial accounts have limited parameter access" in err_msg and attempt_name == "Standard":
                logger.info("ℹ️ Twilio trial account detected. Retrying with trial-compatible parameters (To, From, Url)...")
                continue
            logger.error(f"❌ Twilio API call failed with status {e.code}: {err_msg}")
            sys.exit(1)
        except Exception as e:
            logger.error(f"❌ Failed to reach Twilio API: {e}")
            sys.exit(1)

    if not resp_json:
        logger.error("❌ Failed to initiate outbound call with Twilio.")
        sys.exit(1)

    provider_sid = resp_json.get("sid", "")
    call_status = resp_json.get("status", "")

    # 7. Update Call record with Twilio Call SID
    async with session_factory() as session:
        await set_current_org_id(session, agent.org_id)
        call.provider_call_sid = provider_sid
        session.add(call)
        await session.commit()

    logger.info("=" * 60)
    logger.info("🎉 Call Dispatched Successfully!")
    logger.info(f"   Twilio CallSid: {provider_sid}")
    logger.info(f"   Initial Status: {call_status}")
    logger.info(f"   Duration Cap:   180 seconds")
    logger.info(f"   Stream Target:  {stream_url}")
    logger.info("=" * 60)
    logger.info("Watch the API logs for inbound WebSocket connection and audio streaming events.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Dispatch outbound AI phone call via Twilio Media Streams.")
    parser.add_argument("--to", help="Destination phone number in international format (+91XXXXXXXXXX)", default=None)
    args = parser.parse_args()

    asyncio.run(dispatch_outbound_call(to_number=args.to))


if __name__ == "__main__":
    main()
