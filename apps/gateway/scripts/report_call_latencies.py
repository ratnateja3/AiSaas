"""
Inspects and reports per-turn latency benchmark and events for the latest phone call.

Usage:
    python apps/gateway/scripts/report_call_latencies.py
    python apps/gateway/scripts/report_call_latencies.py --call-id <UUID>
"""

import argparse
import asyncio
import os
import sys
from sqlalchemy import select

workspace = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
for p in [workspace, os.path.join(workspace, "apps", "api", "src"), os.path.join(workspace, "packages", "shared")]:
    if p not in sys.path:
        sys.path.insert(0, p)

from shared.database import get_async_session_factory, set_current_org_id
from shared.models.calls import Call, CallEvent, CallTurn


async def report_latencies(call_id_str: str | None = None) -> None:
    session_factory = get_async_session_factory()
    async with session_factory() as session:
        if call_id_str:
            import uuid
            call_id = uuid.UUID(call_id_str)
            stmt = select(Call).where(Call.id == call_id)
        else:
            stmt = select(Call).order_by(Call.created_at.desc()).limit(1)

        res = await session.execute(stmt)
        call = res.scalar_one_or_none()
        if not call:
            print("No call records found in database.")
            return

        await set_current_org_id(session, call.org_id)

        # Fetch turns
        stmt_turns = (
            select(CallTurn)
            .where(CallTurn.call_id == call.id)
            .order_by(CallTurn.seq.asc())
        )
        res_turns = await session.execute(stmt_turns)
        turns = res_turns.scalars().all()

        # Fetch events
        stmt_events = (
            select(CallEvent)
            .where(CallEvent.call_id == call.id)
            .order_by(CallEvent.created_at.asc())
        )
        res_events = await session.execute(stmt_events)
        events = res_events.scalars().all()

    print("=" * 80)
    print(f"📊 CALL LATENCY & TURN BENCHMARK: {call.id}")
    print(f"   Direction: {call.direction.upper()} | From: {call.from_number} -> To: {call.to_number}")
    print(f"   Status: {call.status} | End Reason: {call.end_reason or 'in_progress'} | Duration: {call.duration_seconds or 0}s")
    print(f"   Provider SID: {call.provider_call_sid or 'N/A'}")
    print("=" * 80)

    if not turns:
        print("No turn records recorded yet for this call.")
    else:
        print(f"{'Seq':<4} | {'Speaker':<9} | {'STT(ms)':<8} | {'LLM(ms)':<8} | {'TTS(ms)':<8} | {'Barge-In':<9} | {'Transcript'}")
        print("-" * 80)
        for t in turns:
            stt = str(t.stt_latency_ms) if t.stt_latency_ms is not None else "-"
            llm = str(t.llm_latency_ms) if t.llm_latency_ms is not None else "-"
            tts = str(t.tts_latency_ms) if t.tts_latency_ms is not None else "-"
            interrupted = "YES ⚡" if t.was_interrupted else "No"
            snippet = (t.text[:40] + "...") if len(t.text) > 40 else t.text
            print(f"{t.seq:<4} | {t.speaker:<9} | {stt:<8} | {llm:<8} | {tts:<8} | {interrupted:<9} | {snippet}")

    print("\n" + "=" * 80)
    print("📑 CALL LIFECYCLE EVENTS:")
    print("-" * 80)
    for e in events:
        ts = e.created_at.strftime("%H:%M:%S.%f")[:-3] if e.created_at else "-"
        print(f"[{ts}] Event: {e.type:<15} Payload: {e.payload}")
    print("=" * 80)


def main() -> None:
    parser = argparse.ArgumentParser(description="Report latency benchmark for latest call.")
    parser.add_argument("--call-id", help="UUID of specific call", default=None)
    args = parser.parse_args()
    asyncio.run(report_latencies(args.call_id))


if __name__ == "__main__":
    main()
