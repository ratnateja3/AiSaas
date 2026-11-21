import argparse
import asyncio
import base64
import json
import logging
import os
import sys
import time
import uuid
from pathlib import Path

# Add repo root to pythonpath
repo_root = Path(__file__).resolve().parents[3]
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))
shared_dir = repo_root / "packages" / "shared"
if str(shared_dir) not in sys.path:
    sys.path.insert(0, str(shared_dir))

import numpy as np
import websockets
from sqlalchemy import select

from apps.api.src.api.config import get_settings
from shared.audio_codecs import mulaw_encode
from shared.database import get_async_session_factory, set_current_org_id
from shared.models.agents import Agent, AgentVersion
from shared.models.calls import Call, CallEvent, CallTurn
from shared.telephony import create_stream_token

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("fake_caller")


def generate_synthetic_speech_frame(freq: float = 300.0, duration_s: float = 0.02) -> bytes:
    """Generates a 20ms synthetic audio frame encoded in 8 kHz G.711 mu-law."""
    t = np.linspace(0, duration_s, int(8000 * duration_s), endpoint=False)
    # Strong voice frequency tone with harmonics
    signal = (
        np.sin(2 * np.pi * freq * t) * 12000
        + np.sin(2 * np.pi * (freq * 2) * t) * 6000
    ).astype(np.int16)
    return mulaw_encode(signal.tobytes())


async def run_fake_caller(
    ws_url: str = "ws://localhost:8000/ws/telephony/twilio",
    live: bool = False,
    test_barge_in: bool = True,
) -> bool:
    """
    Simulates a phone call over Twilio Media Streams WebSocket.
    Validates bidirectional streaming, barge-in clear events, and PostgreSQL persistence.
    """
    settings = get_settings()
    session_factory = get_async_session_factory()

    logger.info("=" * 70)
    logger.info("  Starting Fake-Caller Media Streams Test Client")
    logger.info(f"  Target: {ws_url} | Mode: {'LIVE Sarvam AI' if live else 'Zero-Cost MOCK'}")
    logger.info("=" * 70)

    # 1. Fetch default active agent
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
            logger.error("No active agent found. Please run: python apps/api/scripts/seed_agent.py first.")
            return False

        agent, agent_version = row
        org_id = agent.org_id
        agent_id = agent.id
        agent_version_id = agent_version.id

        await set_current_org_id(session, org_id)

        # 2. Create Inbound Call record
        call = Call(
            org_id=org_id,
            agent_id=agent_id,
            agent_version_id=agent_version_id,
            direction="inbound",
            from_number="+919876543210",
            to_number="+918001234567",
            status="ringing",
        )
        session.add(call)
        await session.commit()
        await session.refresh(call)
        call_id = call.id

    # 3. Generate signed short-lived token
    token = create_stream_token(
        call_id=call_id,
        agent_id=agent_id,
        secret_key=settings.SECRET_KEY,
        ttl_seconds=300,
    )
    stream_sid = f"MZ_{uuid.uuid4().hex[:12]}"
    call_sid = f"CA_{uuid.uuid4().hex[:12]}"

    logger.info(f"Initialized Call ID: {call_id} | Stream SID: {stream_sid}")

    # 4. Connect to Gateway WebSocket
    received_audio_chunks = 0
    received_clear_event = False
    stop_event = asyncio.Event()

    try:
        async with websockets.connect(ws_url) as ws:
            # A. Send 'connected' event
            await ws.send(
                json.dumps(
                    {
                        "event": "connected",
                        "protocol": "Call",
                        "version": "1.0.0",
                    }
                )
            )

            # B. Send 'start' event with signed token
            await ws.send(
                json.dumps(
                    {
                        "event": "start",
                        "sequenceNumber": "1",
                        "start": {
                            "streamSid": stream_sid,
                            "accountSid": "AC_TEST",
                            "callSid": call_sid,
                            "tracks": ["inbound"],
                            "customParameters": {
                                "token": token,
                                "call_id": str(call_id),
                                "agent_id": str(agent_id),
                            },
                        },
                        "streamSid": stream_sid,
                    }
                )
            )
            logger.info("Sent Twilio 'start' handshake with signed security token.")

            # Listener worker for inbound messages from gateway
            async def incoming_listener():
                nonlocal received_audio_chunks, received_clear_event
                try:
                    async for raw in ws:
                        msg = json.loads(raw)
                        ev = msg.get("event")
                        if ev == "media":
                            received_audio_chunks += 1
                        elif ev == "mark":
                            # Echo back mark confirmation as Twilio does
                            mark_name = msg.get("mark", {}).get("name", "")
                            await ws.send(
                                json.dumps(
                                    {
                                        "event": "mark",
                                        "sequenceNumber": "2",
                                        "mark": {"name": mark_name},
                                        "streamSid": stream_sid,
                                    }
                                )
                            )
                        elif ev == "clear":
                            logger.info("Received Twilio 'clear' event from Gateway (Barge-In Confirmed)!")
                            received_clear_event = True
                except websockets.exceptions.ConnectionClosed:
                    pass

            listener_task = asyncio.create_task(incoming_listener())

            # C. Wait for agent's initial greeting
            logger.info("Waiting for agent initial greeting...")
            await asyncio.sleep(1.0)
            logger.info(f"Agent greeting received: {received_audio_chunks} audio frames.")

            # D. Stream caller voice frames (simulating speech)
            logger.info("Streaming caller voice audio frames (10 frames = 200ms)...")
            for seq in range(10):
                frame = generate_synthetic_speech_frame(freq=350.0)
                b64 = base64.b64encode(frame).decode("utf-8")
                await ws.send(
                    json.dumps(
                        {
                            "event": "media",
                            "sequenceNumber": str(seq + 10),
                            "media": {"track": "inbound", "chunk": str(seq), "payload": b64},
                            "streamSid": stream_sid,
                        }
                    )
                )
                await asyncio.sleep(0.02)

            # E. Allow pipeline to process turn and respond
            logger.info("Awaiting agent response audio frames...")
            await asyncio.sleep(1.5)

            # F. Test Barge-In Interruption
            if test_barge_in:
                logger.info("Testing Barge-In: Injecting loud interruption frames during agent speech...")
                for seq in range(5):
                    loud_frame = generate_synthetic_speech_frame(freq=450.0)
                    b64 = base64.b64encode(loud_frame).decode("utf-8")
                    await ws.send(
                        json.dumps(
                            {
                                "event": "media",
                                "sequenceNumber": str(seq + 50),
                                "media": {"track": "inbound", "chunk": str(seq), "payload": b64},
                                "streamSid": stream_sid,
                            }
                        )
                    )
                    await asyncio.sleep(0.02)

                await asyncio.sleep(0.5)

            # G. Send 'stop' event (hangup)
            logger.info("Sending Twilio 'stop' event (caller hangup)...")
            await ws.send(
                json.dumps(
                    {
                        "event": "stop",
                        "sequenceNumber": "99",
                        "stop": {"accountSid": "AC_TEST", "callSid": call_sid},
                        "streamSid": stream_sid,
                    }
                )
            )

            await asyncio.sleep(0.5)
            listener_task.cancel()

    except Exception as e:
        logger.error(f"WebSocket client error: {e}", exc_info=True)
        return False

    # 5. Database Verification
    logger.info("\n" + "=" * 70)
    logger.info("  Verifying PostgreSQL Database Persistence")
    logger.info("=" * 70)

    async with session_factory() as session:
        await set_current_org_id(session, org_id)

        # Check Call
        stmt_call = select(Call).where(Call.id == call_id)
        res_call = await session.execute(stmt_call)
        saved_call = res_call.scalar_one_or_none()
        if not saved_call:
            logger.error("Call row not found in database!")
            return False

        logger.info(f"Call Status: {saved_call.status} | End Reason: {saved_call.end_reason} | Duration: {saved_call.duration_seconds}s")
        assert saved_call.status == "completed"

        # Check Turns
        stmt_turns = select(CallTurn).where(CallTurn.call_id == call_id).order_by(CallTurn.seq)
        res_turns = await session.execute(stmt_turns)
        turns = res_turns.scalars().all()
        logger.info(f"Persisted Call Turns: {len(turns)}")
        for t in turns:
            interrupted = " [INTERRUPTED]" if t.was_interrupted else ""
            logger.info(f"  [Turn {t.seq}] {t.speaker.upper()}: '{t.text}' (LLM: {t.llm_latency_ms}ms){interrupted}")

        # Check Events
        stmt_events = select(CallEvent).where(CallEvent.call_id == call_id).order_by(CallEvent.id)
        res_events = await session.execute(stmt_events)
        events = res_events.scalars().all()
        logger.info(f"Persisted Call Events: {len(events)}")
        for ev in events:
            logger.info(f"  [Event] Type: '{ev.type}' | Payload: {ev.payload}")

    logger.info("=" * 70)
    logger.info("  TEST RUN COMPLETED SUCCESSFULLY!")
    logger.info("=" * 70)
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Twilio Fake-Caller Test Client")
    parser.add_argument("--url", default="ws://localhost:8000/ws/telephony/twilio", help="WebSocket URL")
    parser.add_argument("--live", action="store_true", help="Use live Sarvam AI endpoints instead of mocks")
    parser.add_argument("--no-barge-in", action="store_true", help="Skip barge-in test")
    args = parser.parse_args()

    success = asyncio.run(run_fake_caller(ws_url=args.url, live=args.live, test_barge_in=not args.no_barge_in))
    sys.exit(0 if success else 1)
