import argparse
import asyncio
import datetime
import json
import os
import struct
import sys
import time
from collections.abc import AsyncIterator
from pathlib import Path

# UTF-8 Console Configuration for Windows
if hasattr(sys.stdout, "reconfigure") and sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
if hasattr(sys.stderr, "reconfigure") and sys.stderr.encoding and sys.stderr.encoding.lower() != "utf-8":
    sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[union-attr]

# Add repo root to pythonpath
repo_root = Path(__file__).resolve().parents[3]
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

import sounddevice as sd  # noqa: E402
from apps.gateway.providers.chunker import TTSClauseChunker  # noqa: E402
from apps.gateway.providers.sarvam import (  # noqa: E402
    SARVAM_LLM_MODEL,
    SARVAM_STT_STREAMING_MODEL,
    SARVAM_TTS_MODEL,
    SarvamLLMProvider,
    SarvamSTTProvider,
    SarvamTTSProvider,
    get_default_speaker,
)
from apps.gateway.providers.vad import BargeInController, VoiceActivityDetector  # noqa: E402


def load_env() -> None:
    """Load SARVAM_API_KEY from environment or .env file."""
    if os.getenv("SARVAM_API_KEY"):
        return
    for p in [Path(".env"), repo_root / ".env"]:
        if p.is_file():
            with open(p, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        k, v = line.split("=", 1)
                        os.environ.setdefault(k.strip(), v.strip().strip("\"'"))
            break


def print_audio_devices() -> None:
    """Lists all available input and output audio devices with host API names."""
    print("=" * 70)
    print("  Available Audio Hardware Devices")
    print("=" * 70)
    devices = sd.query_devices()
    host_apis = sd.query_hostapis()
    default_in, default_out = sd.default.device

    print("--- Microphones / Input Devices ---")
    for idx, dev in enumerate(devices):
        if dev["max_input_channels"] > 0:
            api_name = host_apis[dev["hostapi"]]["name"]
            is_def = " [DEFAULT INPUT]" if idx == default_in else ""
            print(f"  [{idx:2d}] {dev['name']} (API: {api_name}, Ch: {dev['max_input_channels']}, Default Rate: {int(dev['default_samplerate'])} Hz){is_def}")

    print("\n--- Speakers / Output Devices ---")
    for idx, dev in enumerate(devices):
        if dev["max_output_channels"] > 0:
            api_name = host_apis[dev["hostapi"]]["name"]
            is_def = " [DEFAULT OUTPUT]" if idx == default_out else ""
            print(f"  [{idx:2d}] {dev['name']} (API: {api_name}, Ch: {dev['max_output_channels']}, Default Rate: {int(dev['default_samplerate'])} Hz){is_def}")
    print("=" * 70)


def resolve_device(device_spec: str | int | None, is_input: bool = True) -> int | None:
    """
    Resolves device argument by integer index or substring match against device name / host API.
    """
    if device_spec is None:
        return None
    try:
        idx = int(device_spec)
        return idx
    except ValueError:
        pass

    spec_lower = str(device_spec).strip().lower()
    devices = sd.query_devices()
    host_apis = sd.query_hostapis()

    for idx, dev in enumerate(devices):
        channels = dev["max_input_channels"] if is_input else dev["max_output_channels"]
        if channels > 0:
            api_name = host_apis[dev["hostapi"]]["name"].lower()
            dev_name = dev["name"].lower()
            if spec_lower in dev_name or spec_lower in api_name:
                return idx

    print(f"[WARNING] Could not find {'input' if is_input else 'output'} device matching '{device_spec}'. Using default.", file=sys.stderr)
    return None


def pcm_to_wav(pcm_bytes: bytes, sample_rate: int = 16000) -> bytes:
    """Prepend a standard 44-byte WAV header to 16-bit linear PCM bytes."""
    data_size = len(pcm_bytes)
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        data_size + 36,
        b"WAVE",
        b"fmt ",
        16,
        1,  # PCM
        1,  # Mono
        sample_rate,
        sample_rate * 2,
        2,
        16,
        b"data",
        data_size,
    )
    return header + pcm_bytes


class LocalVoicePipeline:
    """
    Real-time local voice loop integrating Microphone -> VAD -> STT -> LLM -> TTS -> Speaker
    with low latency streaming, barge-in interruption, debug meters, and session recording.
    """

    def __init__(
        self,
        language_code: str = "te-IN",
        speaker: str | None = None,
        input_device: int | None = None,
        output_device: int | None = None,
        ignore_mic_during_tts: bool = False,
        system_prompt: str | None = None,
        debug: bool = False,
        save_session: bool = False,
        min_speech_rms: float = 75.0,
        snr_threshold: float = 1.8,
        silence_timeout_ms: int = 600,
    ):
        self.language_code = language_code
        self.speaker = speaker or get_default_speaker(language_code)
        self.input_device = input_device
        self.output_device = output_device
        self.ignore_mic_during_tts = ignore_mic_during_tts
        self.debug = debug
        self.save_session = save_session

        self.api_key = os.getenv("SARVAM_API_KEY")
        if not self.api_key:
            raise ValueError("SARVAM_API_KEY must be set in environment or .env file.")

        # Providers
        self.stt = SarvamSTTProvider(api_key=self.api_key, model=SARVAM_STT_STREAMING_MODEL)
        self.llm = SarvamLLMProvider(api_key=self.api_key, model=SARVAM_LLM_MODEL)
        self.tts = SarvamTTSProvider(api_key=self.api_key, model=SARVAM_TTS_MODEL)

        # Audio parameters
        self.mic_sample_rate = 16000
        self.speaker_sample_rate = 22050
        self.frame_duration_ms = 30
        self.frame_bytes = int(self.mic_sample_rate * (self.frame_duration_ms / 1000.0) * 2)  # 960 bytes

        # VAD & Barge-in controllers with calibrated laptop mic thresholds
        self.vad = VoiceActivityDetector(
            sample_rate=self.mic_sample_rate,
            frame_duration_ms=self.frame_duration_ms,
            min_speech_frames=3,
            silence_timeout_ms=silence_timeout_ms,
            initial_noise_rms=35.0,
            snr_threshold=snr_threshold,
            min_speech_rms=min_speech_rms,
        )
        self.barge_in = BargeInController(
            barge_in_consecutive_frames=4,
            sample_rate=self.mic_sample_rate,
            frame_duration_ms=self.frame_duration_ms,
            initial_noise_rms=35.0,
            snr_threshold=snr_threshold,
            min_speech_rms=min_speech_rms,
        )

        # System prompt & conversation history
        default_prompt = (
            "You are a professional, helpful customer service AI voice assistant. "
            "Respond naturally and concisely in 1-2 sentences using the user's language."
        )
        self.system_prompt = system_prompt or default_prompt
        self.conversation_history: list[dict[str, str]] = [
            {"role": "system", "content": self.system_prompt}
        ]

        # Audio Queues & cancellation
        self.loop: asyncio.AbstractEventLoop | None = None
        self.mic_queue: asyncio.Queue[bytes] = asyncio.Queue()
        self.speaker_queue: asyncio.Queue[bytes | None] = asyncio.Queue()
        self.active_turn_cancel: asyncio.Event = asyncio.Event()

        # Playback & Echo Guard state
        self.is_playing: bool = False
        self.last_playback_end_time: float = 0.0
        self.echo_guard_cooldown_ms: int = 800

        # Session Recording setup
        self.turn_counter = 0
        self.session_dir: Path | None = None
        if self.save_session:
            timestamp_str = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            target_dir = repo_root / "sessions" / f"session_{timestamp_str}"
            try:
                target_dir.mkdir(parents=True, exist_ok=True)
                self.session_dir = target_dir
            except Exception as err:
                # Try relative path or temp fallback
                try:
                    rel_dir = Path("sessions") / f"session_{timestamp_str}"
                    rel_dir.mkdir(parents=True, exist_ok=True)
                    self.session_dir = rel_dir
                except Exception:
                    print(f"[WARNING] Could not create session directory '{target_dir}': {err}", file=sys.stderr)
                    self.session_dir = None
                    self.save_session = False

    def _mic_callback(self, indata, frames, time_info, status):
        """Non-blocking PortAudio callback for incoming microphone samples."""
        if status and self.debug:
            print(f"\n[MIC STATUS] {status}", file=sys.stderr)
        if self.loop and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self.mic_queue.put_nowait, bytes(indata))
        else:
            self.mic_queue.put_nowait(bytes(indata))

    def _speaker_callback(self, outdata, frames, time_info, status):
        """Non-blocking PortAudio callback for outgoing speaker audio."""
        if status and self.debug:
            pass

    async def run_speaker_playback(self, output_stream: sd.RawOutputStream) -> None:
        """Dedicated worker feeding PCM chunks to the speaker output stream."""
        loop = asyncio.get_running_loop()
        while True:
            chunk = await self.speaker_queue.get()
            if chunk is None:
                self.speaker_queue.task_done()
                continue

            try:
                if not self.active_turn_cancel.is_set():
                    self.is_playing = True
                    await loop.run_in_executor(None, output_stream.write, chunk)
            except Exception as e:
                if self.debug:
                    print(f"\n[DEBUG Playback Error] {e}", file=sys.stderr)
            finally:
                self.speaker_queue.task_done()
                if self.speaker_queue.empty():
                    self.is_playing = False
                    self.last_playback_end_time = time.monotonic()

    def clear_speaker_queue(self) -> None:
        """Immediately drains pending audio from the speaker queue (barge-in)."""
        while not self.speaker_queue.empty():
            try:
                self.speaker_queue.get_nowait()
                self.speaker_queue.task_done()
            except asyncio.QueueEmpty:
                break
        self.is_playing = False
        self.last_playback_end_time = time.monotonic()

    def flush_mic_queue(self) -> None:
        """Flushes all queued audio frames from the mic queue (echo guard)."""
        count = 0
        while not self.mic_queue.empty():
            try:
                self.mic_queue.get_nowait()
                count += 1
            except asyncio.QueueEmpty:
                break
        if count > 0 and self.debug:
            print(f"  [ECHO GUARD] Flushed {count} buffered mic frames.", flush=True)

    def _print_startup_info(self) -> None:
        """Prints detailed audio device and pipeline configuration at startup."""
        default_in_idx, default_out_idx = sd.default.device
        in_idx = self.input_device if self.input_device is not None else default_in_idx
        out_idx = self.output_device if self.output_device is not None else default_out_idx

        devs = sd.query_devices()
        host_apis = sd.query_hostapis()

        in_info = devs[in_idx]
        out_info = devs[out_idx]
        in_api = host_apis[in_info["hostapi"]]["name"]
        out_api = host_apis[out_info["hostapi"]]["name"]

        print("=" * 70, flush=True)
        print("  Sarvam AI Local Voice Pipeline Loop", flush=True)
        print("=" * 70, flush=True)
        print(f"  Language:          {self.language_code}", flush=True)
        print(f"  TTS Speaker:       {self.speaker}", flush=True)
        print(f"  LLM Model:         {SARVAM_LLM_MODEL}", flush=True)
        print(f"  STT Model:         {SARVAM_STT_STREAMING_MODEL}", flush=True)
        print(f"  TTS Model:         {SARVAM_TTS_MODEL}", flush=True)
        print(f"  Headphones Mode:   {'Echo-Guard Active (--ignore-mic-during-tts)' if self.ignore_mic_during_tts else 'Headphones Assumed (Full Duplex Barge-In Active)'}", flush=True)
        print("-" * 70, flush=True)
        print("  [Audio Hardware Selected]", flush=True)
        print(f"  * Mic Input:       [{in_idx}] {in_info['name']} (API: {in_api}, Channels: {in_info['max_input_channels']})", flush=True)
        print(f"  * Capture Rate:    {self.mic_sample_rate} Hz (16-bit Mono, Frame: {self.frame_duration_ms}ms, {self.frame_bytes} bytes)", flush=True)
        print(f"  * Speaker Output:  [{out_idx}] {out_info['name']} (API: {out_api}, Channels: {out_info['max_output_channels']})", flush=True)
        print(f"  * Playback Rate:   {self.speaker_sample_rate} Hz", flush=True)
        print("-" * 70, flush=True)
        print(f"  [VAD Config]       Min Speech RMS: {self.vad.vad.min_speech_rms:.1f} | SNR: {self.vad.vad.snr_threshold:.1f}x | Silence Timeout: {self.vad.silence_timeout_ms}ms", flush=True)
        if self.save_session:
            print(f"  [Session Storage]  Saving recordings & transcripts to: {self.session_dir}/", flush=True)
        print("=" * 70, flush=True)
        print("  Press Ctrl+C to exit. Start speaking into your microphone...\n", flush=True)

    async def run(self) -> None:
        """Main event loop capturing mic audio and processing voice turns."""
        self.loop = asyncio.get_running_loop()
        self.mic_queue = asyncio.Queue()
        self.speaker_queue = asyncio.Queue()
        self._print_startup_info()

        # Try opening mic stream with helpful error guidance
        try:
            mic_stream = sd.RawInputStream(
                samplerate=self.mic_sample_rate,
                channels=1,
                dtype="int16",
                blocksize=int(self.mic_sample_rate * (self.frame_duration_ms / 1000.0)),
                device=self.input_device,
                callback=self._mic_callback,
            )
        except Exception as exc:
            print(f"\n[DEVICE ERROR] Failed to open microphone stream at {self.mic_sample_rate} Hz: {exc}", file=sys.stderr, flush=True)
            print("Tip: If using Windows WASAPI (Device 9), it requires 48,000 Hz native. Recommended: use MME (e.g. --mic 1) or DirectSound (e.g. --mic 5).\n", file=sys.stderr, flush=True)
            return

        try:
            speaker_stream = sd.RawOutputStream(
                samplerate=self.speaker_sample_rate,
                channels=1,
                dtype="int16",
                device=self.output_device,
            )
        except Exception as exc:
            print(f"\n[DEVICE ERROR] Failed to open speaker stream: {exc}", file=sys.stderr, flush=True)
            return

        with mic_stream, speaker_stream:
            playback_task = asyncio.create_task(self.run_speaker_playback(speaker_stream))
            try:
                while True:
                    try:
                        await self._process_turn()
                    except asyncio.CancelledError:
                        raise
                    except Exception as turn_err:
                        import traceback
                        print(f"\n[TURN ERROR] Unexpected error in turn processing: {turn_err}", file=sys.stderr, flush=True)
                        traceback.print_exc()
                        await asyncio.sleep(0.5)
            except asyncio.CancelledError:
                pass
            finally:
                playback_task.cancel()

    async def _process_turn(self) -> None:
        """Orchestrates a single conversational turn with live STT streaming, echo guard, and barge-in."""
        self.vad.reset()
        stt_audio_queue: asyncio.Queue[bytes | None] = asyncio.Queue()

        turn_user_pcm = bytearray()
        turn_agent_pcm = bytearray()
        is_in_turn = False
        stt_task: asyncio.Task[str] | None = None

        t_last_speech: float = 0.0
        t_eos_trigger: float = 0.0

        if not self.debug:
            print("Listening for speech...", flush=True)
        else:
            print("  [DEBUG] Mic stream listening... Speak into microphone to trigger turn.", flush=True)

        async def _run_stt_stream() -> str:
            async def stt_stream_gen() -> AsyncIterator[bytes]:
                while True:
                    chunk = await stt_audio_queue.get()
                    if chunk is None:
                        break
                    yield chunk

            transcript = ""
            try:
                async for event in self.stt.stream_transcribe(stt_stream_gen(), language_code=self.language_code):
                    if event.event_type == "partial":
                        print(f"\r  [STT Partial] {event.text}", end="", flush=True)
                    elif event.event_type == "final":
                        transcript = event.text.strip()
                        break
            except Exception as err:
                print(f"\n  [STT Error] {err}", file=sys.stderr)
            return transcript

        # 1. Capture microphone frames, evaluate VAD, and stream STT live
        while True:
            frame = await self.mic_queue.get()

            # Echo Guard check: Ignore mic frames while TTS is playing or in 800ms hangover
            now_t = time.monotonic()
            if self.is_playing or (self.ignore_mic_during_tts and (now_t - self.last_playback_end_time < 0.8)):
                continue

            # Real-time debug meter display during idle/listening
            rms, noise_rms, threshold, is_speech_frame = self.vad.vad.get_metrics(frame)

            if self.debug and not is_in_turn:
                bar_len = 20
                scale_max = max(threshold * 2.5, 200.0)
                filled = min(bar_len, int((rms / scale_max) * bar_len))
                bar = "=" * filled + "-" * (bar_len - filled)
                status_str = "SPEECH " if is_speech_frame else "SILENCE"
                sys.stdout.write(f"\r  [VAD METER] RMS: {rms:6.1f} | Noise: {noise_rms:5.1f} | Thresh: {threshold:5.1f} | [{bar}] ({status_str})")
                sys.stdout.flush()

            is_speech, is_eos = self.vad.process_frame(frame)

            if is_speech:
                if not is_in_turn:
                    is_in_turn = True
                    if self.debug:
                        sys.stdout.write("\n")
                    print("  [VAD] User started speaking (streaming live to STT)...", flush=True)
                    stt_task = asyncio.create_task(_run_stt_stream())
                turn_user_pcm.extend(frame)
                await stt_audio_queue.put(frame)

            elif is_in_turn:
                turn_user_pcm.extend(frame)
                await stt_audio_queue.put(frame)

                if is_eos:
                    t_last_speech = self.vad.last_speech_time or time.monotonic()
                    t_eos_trigger = self.vad.eos_time or time.monotonic()
                    print("  [VAD] End-of-Speech detected (Silence threshold reached).", flush=True)
                    await stt_audio_queue.put(None)
                    break

        # 2. Await Real-Time STT final result
        user_transcript = ""
        if stt_task is not None:
            user_transcript = await stt_task

        t_stt_final = time.monotonic()

        # Prompt 2: Clean output "You said: ..."
        print(f"\nYou said: {user_transcript if user_transcript else '(No speech recognized)'}")

        if not user_transcript:
            print("  [INFO] Empty transcript received. Resuming listening...\n")
            return

        # 3. Stream Conversational LLM -> TTS with Active Playback & Barge-In Monitoring
        self.conversation_history.append({"role": "user", "content": user_transcript})
        self.active_turn_cancel.clear()

        t_first_token: float | None = None
        t_first_audio: float | None = None
        t_speaker_start: float | None = None

        chunker = TTSClauseChunker(min_chars_strong=6, min_chars_weak=22)
        spoken_clauses: list[str] = []

        self.barge_in.reset()
        self.barge_in.start_agent_speech(start_time=time.monotonic())
        self.vad.freeze_adaptation()  # Freeze VAD noise floor during playback
        self.is_playing = True

        playback_done_event = asyncio.Event()
        interrupted = False

        async def _synthesize_and_stream() -> None:
            nonlocal t_first_token, t_first_audio, t_speaker_start
            async def token_generator() -> AsyncIterator[str]:
                nonlocal t_first_token
                try:
                    async for token in self.llm.stream_complete(self.conversation_history, max_tokens=150):
                        if self.active_turn_cancel.is_set():
                            break
                        if t_first_token is None:
                            t_first_token = time.monotonic()
                        yield token
                except asyncio.CancelledError:
                    pass

            async def clause_generator() -> AsyncIterator[str]:
                nonlocal spoken_clauses
                async for clause in chunker.chunk_stream(token_generator()):
                    if self.active_turn_cancel.is_set():
                        break
                    spoken_clauses.append(clause)
                    est_duration = max(0.8, len(clause) / 12.0)
                    self.barge_in.register_clause(clause, est_duration)
                    yield clause

            try:
                async for audio_chunk in self.tts.stream_synthesize(
                    clause_generator(),
                    language_code=self.language_code,
                    speaker=self.speaker,
                ):
                    if self.active_turn_cancel.is_set():
                        break

                    now = time.monotonic()
                    if t_first_audio is None:
                        t_first_audio = now
                    if t_speaker_start is None:
                        t_speaker_start = now

                    turn_agent_pcm.extend(audio_chunk)
                    await self.speaker_queue.put(audio_chunk)

                # Wait for all queued audio chunks to finish playing through the speaker
                if not self.active_turn_cancel.is_set():
                    await self.speaker_queue.join()

            except asyncio.CancelledError:
                pass
            except Exception as tts_err:
                print(f"\n  [TTS Error] {tts_err}", file=sys.stderr)
            finally:
                playback_done_event.set()

        async def _monitor_mic_during_playback() -> None:
            nonlocal interrupted
            while not playback_done_event.is_set():
                try:
                    mic_frame = await asyncio.wait_for(self.mic_queue.get(), timeout=0.05)
                except TimeoutError:
                    continue

                if self.ignore_mic_during_tts:
                    # Echo guard: drop mic frames completely during active agent speech
                    continue

                # Headphones mode: check for user barge-in interruption
                if self.barge_in.process_mic_frame(mic_frame):
                    interrupted = True
                    print("\n⚡ [BARGE-IN] Interruption detected! Stopping playback and cancelling tasks...", flush=True)
                    self.active_turn_cancel.set()
                    self.clear_speaker_queue()
                    playback_done_event.set()
                    break

        synth_task = asyncio.create_task(_synthesize_and_stream())
        monitor_task = asyncio.create_task(_monitor_mic_during_playback())

        await playback_done_event.wait()

        # Cancel tasks if still running
        if not synth_task.done():
            synth_task.cancel()
            try:
                await synth_task
            except asyncio.CancelledError:
                pass

        if not monitor_task.done():
            monitor_task.cancel()
            try:
                await monitor_task
            except asyncio.CancelledError:
                pass

        self.is_playing = False
        self.last_playback_end_time = time.monotonic()
        self.barge_in.stop_agent_speech()

        # 4. Handle Barge-In Text Truncation & History
        if interrupted:
            spoken_text = self.barge_in.get_spoken_text_on_interruption()
            full_assistant_reply = (spoken_text + " [interrupted]").strip()
            print(f"  [BARGE-IN] Truncated assistant response kept in history: \"{spoken_text}\"")
        else:
            full_assistant_reply = " ".join(spoken_clauses)

        print(f"Agent: {full_assistant_reply}\n")
        self.conversation_history.append({"role": "assistant", "content": full_assistant_reply})

        # Echo Guard Post-Playback Cooldown:
        if self.ignore_mic_during_tts and not interrupted:
            if self.debug:
                print("  [ECHO GUARD] 800ms post-playback cooldown active...", flush=True)
            await asyncio.sleep(0.800)
            self.flush_mic_queue()

        # Unfreeze VAD noise floor
        self.vad.unfreeze_adaptation()

        # 5. Print Detailed Latency Dashboard
        t_ft = t_first_token or t_stt_final
        t_fa = t_first_audio or t_stt_final
        t_sp = t_speaker_start or t_stt_final

        self._print_latency_dashboard(
            t_last_speech=t_last_speech,
            t_eos_trigger=t_eos_trigger,
            t_stt_final=t_stt_final,
            t_first_token=t_ft,
            t_first_audio=t_fa,
            t_speaker_start=t_sp,
            user_text=user_transcript,
            agent_text=full_assistant_reply,
        )

        # 6. Save Session Artifacts (--save-session)
        if self.save_session and self.session_dir:
            self.turn_counter += 1
            self._save_turn_session(
                turn_idx=self.turn_counter,
                user_pcm=bytes(turn_user_pcm),
                agent_pcm=bytes(turn_agent_pcm),
                user_text=user_transcript,
                agent_text=full_assistant_reply,
                latencies={
                    "eos_to_stt_ms": (t_stt_final - t_eos_trigger) * 1000,
                    "eos_to_ttft_ms": (t_ft - t_eos_trigger) * 1000,
                    "eos_to_ttfab_ms": (t_fa - t_eos_trigger) * 1000,
                    "user_to_stt_ms": (t_stt_final - t_last_speech) * 1000,
                    "user_to_ttft_ms": (t_ft - t_last_speech) * 1000,
                    "user_to_ttfab_ms": (t_fa - t_last_speech) * 1000,
                },
            )

    def _save_turn_session(
        self,
        turn_idx: int,
        user_pcm: bytes,
        agent_pcm: bytes,
        user_text: str,
        agent_text: str,
        latencies: dict[str, float],
    ) -> None:
        """Saves turn WAV files and appends to transcript log."""
        if not self.session_dir:
            return

        user_wav_path = self.session_dir / f"turn_{turn_idx:03d}_user.wav"
        agent_wav_path = self.session_dir / f"turn_{turn_idx:03d}_agent.wav"

        with open(user_wav_path, "wb") as f:
            f.write(pcm_to_wav(user_pcm, sample_rate=self.mic_sample_rate))

        if agent_pcm:
            with open(agent_wav_path, "wb") as f:
                f.write(pcm_to_wav(agent_pcm, sample_rate=self.speaker_sample_rate))

        # Append to transcript.txt
        transcript_file = self.session_dir / "transcript.txt"
        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(transcript_file, "a", encoding="utf-8") as f:
            f.write(f"--- Turn {turn_idx} ({now_str}) ---\n")
            f.write(f"You said: {user_text}\n")
            f.write(f"Agent:    {agent_text}\n")
            f.write(f"Latencies: STT={latencies['eos_to_stt_ms']:.1f}ms | TTFT={latencies['eos_to_ttft_ms']:.1f}ms | TTFAB={latencies['eos_to_ttfab_ms']:.1f}ms\n\n")

        # Append to session.json
        json_file = self.session_dir / "session.json"
        data: list[dict] = []
        if json_file.exists():
            try:
                data = json.loads(json_file.read_text(encoding="utf-8"))
            except Exception:
                data = []

        data.append({
            "turn": turn_idx,
            "timestamp": now_str,
            "user_transcript": user_text,
            "agent_response": agent_text,
            "user_audio_file": user_wav_path.name,
            "agent_audio_file": agent_wav_path.name if agent_pcm else None,
            "latencies_ms": latencies,
        })
        json_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"  [SESSION] Saved Turn {turn_idx} to: {self.session_dir.name}/\n")

    def _print_latency_dashboard(
        self,
        t_last_speech: float,
        t_eos_trigger: float,
        t_stt_final: float,
        t_first_token: float,
        t_first_audio: float,
        t_speaker_start: float,
        user_text: str,
        agent_text: str,
    ) -> None:
        """Prints a standardized latency summary comparing EOS and Last Speech benchmarks."""
        eos_to_stt = (t_stt_final - t_eos_trigger) * 1000
        eos_to_ttft = (t_first_token - t_eos_trigger) * 1000
        eos_to_ttfab = (t_first_audio - t_eos_trigger) * 1000
        eos_to_speaker = (t_speaker_start - t_eos_trigger) * 1000

        user_to_stt = (t_stt_final - t_last_speech) * 1000
        user_to_ttft = (t_first_token - t_last_speech) * 1000
        user_to_ttfab = (t_first_audio - t_last_speech) * 1000
        user_to_speaker = (t_speaker_start - t_last_speech) * 1000

        print("=" * 68)
        print("                 TURN LATENCY BENCHMARK SUMMARY                 ")
        print("=" * 68)
        print("  Pipeline Stage                  | From End-of-Silence | From Last Speech")
        print("  " + "-" * 64)
        print(f"  1. STT Final Transcript         | {eos_to_stt:8.1f} ms      | {user_to_stt:8.1f} ms")
        print(f"  2. Time-to-First-Token (TTFT)   | {eos_to_ttft:8.1f} ms      | {user_to_ttft:8.1f} ms")
        print(f"  3. Time-to-First-Audio (TTFAB)  | {eos_to_ttfab:8.1f} ms      | {user_to_ttfab:8.1f} ms")
        print(f"  4. Speaker Playback Start       | {eos_to_speaker:8.1f} ms      | {user_to_speaker:8.1f} ms")
        print("=" * 68 + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Local Voice Loop with VAD, Barge-In, and Latency Benchmarking.")
    parser.add_argument("--list-devices", action="store_true", help="List all available audio input/output devices and exit.")
    parser.add_argument("--debug", action="store_true", help="Show live mic level meter, VAD states, and device specs.")
    parser.add_argument("--save-session", action="store_true", help="Record audio and transcripts of each turn into sessions/ folder.")
    parser.add_argument("--lang", default=os.getenv("SARVAM_VOICE_LANGUAGE", "te-IN"), help="Language code (default: te-IN; supports hi-IN, ta-IN, kn-IN, etc.)")
    parser.add_argument("--speaker", default=None, help="TTS Speaker name (e.g. kavitha, aditya)")
    parser.add_argument("--mic", "--input-device", default=None, help="Microphone device index or name substring")
    parser.add_argument("--speaker-device", "--output-device", default=None, help="Speaker device index or name substring")
    parser.add_argument("--min-rms", type=float, default=75.0, help="Minimum RMS volume to detect speech (default: 75.0)")
    parser.add_argument("--snr", type=float, default=1.8, help="SNR threshold multiplier above noise floor (default: 1.8)")
    parser.add_argument("--silence-ms", type=int, default=600, help="Silence timeout in ms to trigger end of turn (default: 600)")
    parser.add_argument(
        "--ignore-mic-during-tts",
        action="store_true",
        help="Ignore microphone audio while agent is speaking (prevents speaker echo from triggering false barge-in)",
    )
    parser.add_argument("--prompt", default=None, help="Custom system prompt for the agent")
    args = parser.parse_args()

    if args.list_devices:
        print_audio_devices()
        sys.exit(0)

    load_env()

    in_dev = resolve_device(args.mic, is_input=True)
    out_dev = resolve_device(args.speaker_device, is_input=False)

    pipeline = LocalVoicePipeline(
        language_code=args.lang,
        speaker=args.speaker,
        input_device=in_dev,
        output_device=out_dev,
        ignore_mic_during_tts=args.ignore_mic_during_tts,
        system_prompt=args.prompt,
        debug=args.debug,
        save_session=args.save_session,
        min_speech_rms=args.min_rms,
        snr_threshold=args.snr,
        silence_timeout_ms=args.silence_ms,
    )

    try:
        asyncio.run(pipeline.run())
    except KeyboardInterrupt:
        print("\n[INFO] Voice loop stopped by user. Goodbye!")


if __name__ == "__main__":
    main()
