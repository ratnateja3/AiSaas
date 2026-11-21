import asyncio
import base64
import logging
import time
import uuid
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import update

from apps.gateway.providers.base import LLMProvider, STTProvider, TTSProvider
from apps.gateway.providers.chunker import TTSClauseChunker
from apps.gateway.providers.vad import EnergyVAD
from shared.audio_codecs import mulaw_decode, pcm16_to_mulaw
from shared.database import get_async_session_factory, set_current_org_id
from shared.models.calls import Call, CallEvent, CallTurn
from shared.telephony import TwilioTelephonyProvider

logger = logging.getLogger("gateway.telephony_pipeline")


class TelephonyVoicePipeline:
    """
    Full-duplex real-time telephony voice pipeline bridging telephony WebSocket streams
    with Sarvam AI (or Mock) STT, LLM, and TTS providers.

    Features:
    - Phone turn detection driven by Sarvam realtime STT endpoint events (or mock).
    - Energy VAD dedicated strictly to low-latency barge-in interruption.
    - Mark tracking to truncate conversation history after barge-in.
    - Low-latency 8 kHz streaming directly to caller.
    - Maximum duration (3m cap during testing) & silence timeouts.
    - Row-Level Security (RLS) compliant DB persistence for calls, turns, and events.
    """

    def __init__(
        self,
        call_id: uuid.UUID,
        agent_id: uuid.UUID,
        org_id: uuid.UUID,
        stream_sid: str,
        stt: STTProvider,
        llm: LLMProvider,
        tts: TTSProvider,
        send_ws_message: Callable[[str], Coroutine[Any, Any, None]],
        system_prompt: str,
        first_message: str | None = None,
        language_code: str = "te-IN",
        speaker: str = "kavitha",
        max_call_seconds: int = 180,
        silence_timeout_seconds: int = 15,
        barge_in_consecutive_frames: int = 3,
        min_speech_rms: float = 75.0,
        snr_threshold: float = 1.8,
    ):
        self.call_id = call_id
        self.agent_id = agent_id
        self.org_id = org_id
        self.stream_sid = stream_sid
        self.stt = stt
        self.llm = llm
        self.tts = tts
        self.send_ws_message = send_ws_message
        self.system_prompt = system_prompt
        self.first_message = first_message
        self.language_code = language_code
        self.speaker = speaker
        self.max_call_seconds = max_call_seconds
        self.silence_timeout_seconds = silence_timeout_seconds
        self.barge_in_consecutive_frames = barge_in_consecutive_frames

        self.telephony = TwilioTelephonyProvider()
        self.session_factory = get_async_session_factory()

        # Dedicated energy VAD for barge-in with per-call noise tracking
        self.barge_in_vad = EnergyVAD(
            sample_rate=8000,
            frame_duration_ms=20,
            initial_noise_rms=30.0,
            snr_threshold=snr_threshold,
            min_speech_rms=min_speech_rms,
        )

        # Conversation state
        self.conversation_history: list[dict[str, str]] = [
            {"role": "system", "content": self.system_prompt}
        ]
        self.turn_seq = 0
        self.is_agent_speaking = False
        self.consecutive_barge_in_frames = 0
        self.active_turn_cancel: asyncio.Event = asyncio.Event()

        # Mark tracking: mark_name -> cumulative text spoken up to that mark
        self.mark_to_text: dict[str, str] = {}
        self.last_confirmed_text = ""
        self.current_agent_turn_text = ""
        self.first_audio_sent = False

        # Timers & lifecycle
        self.call_start_time = time.monotonic()
        self.last_speech_time = time.monotonic()
        self.is_call_active = True
        self.background_tasks: set[asyncio.Task[Any]] = set()

        # Inbound audio queue to STT
        self.inbound_audio_queue: asyncio.Queue[bytes] = asyncio.Queue()

    async def start(self) -> None:
        """Initializes the call session in the DB, sends the first greeting, and starts background workers."""
        logger.info(f"Starting TelephonyVoicePipeline for call {self.call_id} (stream {self.stream_sid})")

        # 1. Update call status in DB with RLS
        await self._record_call_start()

        # 2. Launch background STT reader task
        stt_task = asyncio.create_task(self._run_stt_loop())
        self.background_tasks.add(stt_task)
        stt_task.add_done_callback(self.background_tasks.discard)

        # 3. Launch watchdog task (max duration & silence timeout)
        watchdog_task = asyncio.create_task(self._run_watchdog())
        self.background_tasks.add(watchdog_task)
        watchdog_task.add_done_callback(self.background_tasks.discard)

        # 4. Speak initial greeting if configured
        if self.first_message:
            greeting_task = asyncio.create_task(self._speak_agent_message(self.first_message, is_greeting=True))
            self.background_tasks.add(greeting_task)
            greeting_task.add_done_callback(self.background_tasks.discard)

    async def handle_inbound_media(self, payload_base64: str) -> None:
        """Processes an incoming media frame from caller."""
        if not self.is_call_active:
            return

        try:
            mulaw_bytes = base64.b64decode(payload_base64)
        except Exception as e:
            logger.warning(f"Failed to base64 decode media frame: {e}")
            return

        # Decode to 8 kHz linear PCM
        pcm_bytes = mulaw_decode(mulaw_bytes)

        # 1. Check for barge-in interruption if agent is currently speaking
        if self.is_agent_speaking:
            is_speech = self.barge_in_vad.is_speech(pcm_bytes)
            if is_speech:
                self.consecutive_barge_in_frames += 1
                if self.consecutive_barge_in_frames >= self.barge_in_consecutive_frames:
                    await self._handle_barge_in()
            else:
                self.consecutive_barge_in_frames = 0
        else:
            # When agent is not speaking, update ambient noise floor adaptation
            self.barge_in_vad.get_metrics(pcm_bytes)

        # 2. Feed audio into STT worker queue
        await self.inbound_audio_queue.put(pcm_bytes)

    async def handle_mark(self, mark_name: str) -> None:
        """Acknowledges a mark event returned by the caller / provider."""
        if mark_name in self.mark_to_text:
            self.last_confirmed_text = self.mark_to_text[mark_name]
            logger.debug(f"Mark acknowledged '{mark_name}': confirmed text: '{self.last_confirmed_text}'")

    async def _handle_barge_in(self) -> None:
        """Handles user interruption: sends clear to provider, cancels synthesis, and truncates history."""
        logger.info(f"⚡ [BARGE-IN DETECTED] Interruption detected on call {self.call_id}! Flushing playback buffer.")
        self.is_agent_speaking = False
        self.consecutive_barge_in_frames = 0

        # Send clear message to provider edge
        clear_msg = self.telephony.format_clear_message(self.stream_sid)
        await self.send_ws_message(clear_msg)

        # Signal turn cancellation to stop ongoing LLM and TTS chunk tasks
        self.active_turn_cancel.set()

        # Truncate assistant history in conversation memory to what was confirmed heard
        if self.conversation_history and self.conversation_history[-1]["role"] == "assistant":
            actual_spoken = self.last_confirmed_text.strip()
            if actual_spoken:
                self.conversation_history[-1]["content"] = actual_spoken
            else:
                self.conversation_history.pop()

        # Record barge-in event in DB
        await self._record_event("barge_in", {"mark": self.last_confirmed_text})

    async def _run_stt_loop(self) -> None:
        """Continuously feeds audio stream into STT provider and handles turn events."""
        async def audio_generator():
            while self.is_call_active:
                chunk = await self.inbound_audio_queue.get()
                yield chunk

        try:
            async for event in self.stt.stream_transcribe(audio_generator(), language_code=self.language_code):
                if not self.is_call_active:
                    break

                if event.event_type == "speech_start":
                    self.last_speech_time = time.monotonic()
                    logger.debug(f"Caller speech started (call {self.call_id})")

                elif event.event_type == "final" and event.text.strip():
                    self.last_speech_time = time.monotonic()
                    user_text = event.text.strip()
                    logger.info(f"Caller [{self.language_code}]: {user_text}")

                    # Process user turn
                    asyncio.create_task(self._process_user_turn(user_text))

        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"Error in STT stream loop: {e}", exc_info=True)

    async def _process_user_turn(self, user_text: str) -> None:
        """Processes a finalized caller turn through LLM and TTS pipeline."""
        self.turn_seq += 1
        turn_start_time = time.monotonic()

        # 1. Record caller turn in DB
        await self._record_turn(
            seq=self.turn_seq,
            speaker="caller",
            text=user_text,
            language=self.language_code,
            start_ms=int((turn_start_time - self.call_start_time) * 1000),
        )

        self.conversation_history.append({"role": "user", "content": user_text})
        self.active_turn_cancel.clear()
        self.is_agent_speaking = True
        self.barge_in_vad.freeze_adaptation()

        # 2. Stream tokens from LLM
        llm_start = time.monotonic()
        first_token_time: float | None = None
        full_response_text = ""
        chunker = TTSClauseChunker()

        try:
            async for token in self.llm.stream_complete(self.conversation_history):
                if self.active_turn_cancel.is_set():
                    logger.info("Turn cancelled during LLM generation due to barge-in.")
                    break

                if first_token_time is None:
                    first_token_time = time.monotonic()

                full_response_text += token
                ready_clauses = chunker.process_token(token)
                for clause in ready_clauses:
                    await self._stream_clause_tts(clause)

            # Flush remaining clause buffer
            remaining = chunker.flush()
            if remaining and not self.active_turn_cancel.is_set():
                for rem_clause in remaining:
                    await self._stream_clause_tts(rem_clause)

        except asyncio.CancelledError:
            pass
        except Exception as err:
            logger.error(f"Error in LLM/TTS generation: {err}", exc_info=True)

        ttft_ms = int((first_token_time - llm_start) * 1000) if first_token_time else None
        was_interrupted = self.active_turn_cancel.is_set()

        # 3. Add to conversation history
        final_text = self.last_confirmed_text if was_interrupted else full_response_text
        if final_text.strip():
            self.conversation_history.append({"role": "assistant", "content": final_text.strip()})

        # 4. Record agent turn in DB
        self.turn_seq += 1
        await self._record_turn(
            seq=self.turn_seq,
            speaker="agent",
            text=final_text.strip() or full_response_text.strip(),
            language=self.language_code,
            llm_latency_ms=ttft_ms,
            was_interrupted=was_interrupted,
        )

        self.is_agent_speaking = False
        self.barge_in_vad.unfreeze_adaptation()

    async def _stream_clause_tts(self, clause: str) -> None:
        """Synthesizes a single text clause to 8 kHz audio and streams frames to caller."""
        if not clause.strip() or self.active_turn_cancel.is_set():
            return

        audio_bytes = await self.tts.synthesize(
            clause,
            language_code=self.language_code,
            speaker=self.speaker,
        )

        if self.active_turn_cancel.is_set():
            return

        # Ensure audio is 8 kHz mu-law:
        # If synthesize produced linear PCM (either 8 kHz or 22.05 kHz), convert/resample to 8 kHz mu-law
        # Check byte size: 8 kHz 16-bit PCM -> mu-law
        if len(audio_bytes) > 0:
            mulaw_audio = pcm16_to_mulaw(audio_bytes, orig_sr=8000, target_sr=8000)
        else:
            mulaw_audio = b""

        # Send in 20ms chunks (160 bytes per frame at 8 kHz mu-law)
        chunk_size = 160
        for i in range(0, len(mulaw_audio), chunk_size):
            if self.active_turn_cancel.is_set():
                break
            frame = mulaw_audio[i : i + chunk_size]
            b64_frame = base64.b64encode(frame).decode("utf-8")
            media_msg = self.telephony.format_media_chunk(self.stream_sid, b64_frame)
            await self.send_ws_message(media_msg)
            if not self.first_audio_sent:
                self.first_audio_sent = True
                logger.info(f"🔊 [FIRST AUDIO SENT] First audio chunk dispatched to caller (streamSid={self.stream_sid})")
            # 20ms frame pacing
            await asyncio.sleep(0.018)

        # Attach mark event for this clause
        mark_id = f"m_{self.turn_seq}_{len(self.mark_to_text)}"
        self.current_agent_turn_text += " " + clause
        self.mark_to_text[mark_id] = self.current_agent_turn_text.strip()
        mark_msg = self.telephony.format_mark_message(self.stream_sid, mark_id)
        await self.send_ws_message(mark_msg)

    async def _speak_agent_message(self, message: str, is_greeting: bool = False) -> None:
        """Directly synthesizes and speaks a standalone message (greeting or prompt)."""
        self.is_agent_speaking = True
        self.barge_in_vad.freeze_adaptation()

        await self._stream_clause_tts(message)

        self.conversation_history.append({"role": "assistant", "content": message})
        self.turn_seq += 1
        await self._record_turn(
            seq=self.turn_seq,
            speaker="agent",
            text=message,
            language=self.language_code,
        )

        self.is_agent_speaking = False
        self.barge_in_vad.unfreeze_adaptation()

    async def _run_watchdog(self) -> None:
        """Enforces max call duration cap and silence timeouts."""
        while self.is_call_active:
            await asyncio.sleep(2.0)
            elapsed = time.monotonic() - self.call_start_time

            # 1. Max duration check
            if elapsed >= self.max_call_seconds:
                logger.info(f"Max call duration ({self.max_call_seconds}s) reached for call {self.call_id}.")
                await self.end_call(reason="timeout")
                break

            # 2. Silence timeout check
            silence_elapsed = time.monotonic() - self.last_speech_time
            if silence_elapsed >= self.silence_timeout_seconds and not self.is_agent_speaking:
                logger.info(f"Silence timeout ({self.silence_timeout_seconds}s) reached for call {self.call_id}.")
                await self.end_call(reason="timeout")
                break

    async def end_call(self, reason: str = "caller_hangup") -> None:
        """Finalizes the call session and updates duration/status in DB."""
        if not self.is_call_active:
            return
        self.is_call_active = False

        duration_sec = int(time.monotonic() - self.call_start_time)
        logger.info(f"📴 [CALL ENDED] Call {self.call_id} ended: reason='{reason}', duration={duration_sec}s")

        # Cancel all background tasks
        for task in self.background_tasks:
            task.cancel()

        # Update DB record with RLS
        try:
            async with self.session_factory() as session:
                await set_current_org_id(session, self.org_id)
                stmt = (
                    update(Call)
                    .where(Call.id == self.call_id)
                    .values(
                        status="completed",
                        end_reason=reason,
                        ended_at=datetime.now(UTC),
                        duration_seconds=duration_sec,
                        billable_seconds=max(duration_sec, 60),
                    )
                )
                await session.execute(stmt)
                # Record hangup event
                event = CallEvent(call_id=self.call_id, type="hangup", payload={"reason": reason, "duration": duration_sec})
                session.add(event)
                await session.commit()
        except Exception as e:
            logger.error(f"Failed to record call end in DB: {e}")

    async def _record_call_start(self) -> None:
        """Updates call status to in_progress and records answered_at."""
        try:
            async with self.session_factory() as session:
                await set_current_org_id(session, self.org_id)
                stmt = (
                    update(Call)
                    .where(Call.id == self.call_id)
                    .values(
                        status="in_progress",
                        answered_at=datetime.now(UTC),
                        provider_call_sid=self.stream_sid,
                    )
                )
                await session.execute(stmt)
                event = CallEvent(call_id=self.call_id, type="answered", payload={"stream_sid": self.stream_sid})
                session.add(event)
                await session.commit()
        except Exception as e:
            logger.error(f"Failed to record call start in DB: {e}")

    async def _record_turn(
        self,
        seq: int,
        speaker: str,
        text: str,
        language: str | None = None,
        start_ms: int | None = None,
        end_ms: int | None = None,
        stt_latency_ms: int | None = None,
        llm_latency_ms: int | None = None,
        tts_latency_ms: int | None = None,
        was_interrupted: bool = False,
    ) -> None:
        """Persists a conversation turn into call_turns table."""
        try:
            async with self.session_factory() as session:
                await set_current_org_id(session, self.org_id)
                turn = CallTurn(
                    call_id=self.call_id,
                    seq=seq,
                    speaker=speaker,
                    text=text,
                    language=language,
                    start_ms=start_ms,
                    end_ms=end_ms,
                    stt_latency_ms=stt_latency_ms,
                    llm_latency_ms=llm_latency_ms,
                    tts_latency_ms=tts_latency_ms,
                    was_interrupted=was_interrupted,
                )
                session.add(turn)
                await session.commit()
        except Exception as e:
            logger.error(f"Failed to record call turn in DB: {e}")

    async def _record_event(self, event_type: str, payload: dict[str, Any]) -> None:
        """Persists an event into call_events table."""
        try:
            async with self.session_factory() as session:
                await set_current_org_id(session, self.org_id)
                event = CallEvent(call_id=self.call_id, type=event_type, payload=payload)
                session.add(event)
                await session.commit()
        except Exception as e:
            logger.error(f"Failed to record call event in DB: {e}")
