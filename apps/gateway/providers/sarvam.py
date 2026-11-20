import asyncio
import base64
import io
import logging
import os
from collections.abc import AsyncIterator

from sarvamai import AsyncSarvamAI
from sarvamai.types import RealtimeAudioInput, RealtimeEnd, RealtimeFlush

from .base import LLMProvider, STTEvent, STTProvider, TTSProvider

logger = logging.getLogger("gateway.providers.sarvam")

# Supported models
SARVAM_STT_STREAMING_MODEL = "saaras:v3-realtime"
SARVAM_STT_BATCH_MODEL = "saaras:v3"
SARVAM_LLM_MODEL = "sarvam-105b-conversations"
SARVAM_TTS_MODEL = "bulbul:v3"

# Default recommended speaker per Indic language for bulbul:v3
DEFAULT_SPEAKERS: dict[str, str] = {
    "te-IN": "kavitha",
    "hi-IN": "aditya",
    "ta-IN": "valluvar",
    "kn-IN": "sapna",
    "bn-IN": "anushka",
    "mr-IN": "aditi",
    "gu-IN": "aditya",
    "ml-IN": "aditya",
    "pa-IN": "aditya",
    "od-IN": "aditya",
    "en-IN": "aditya",
}

# Known supported speakers
VALID_SPEAKERS: set[str] = {
    "kavitha",
    "aditya",
    "ritu",
    "valluvar",
    "amudha",
    "sapna",
    "anushka",
    "aditi",
    "priya",
    "rohan",
}


def get_default_speaker(language_code: str) -> str:
    """Returns the default high-quality speaker persona for a language code."""
    return DEFAULT_SPEAKERS.get(language_code, "kavitha" if language_code == "te-IN" else "aditya")


class SarvamSTTProvider(STTProvider):
    """
    Sarvam AI Speech-to-Text provider supporting both real-time WebSocket streaming
    (saaras:v3-realtime) and batch REST transcription (saaras:v3).
    """

    def __init__(self, api_key: str | None = None, model: str = SARVAM_STT_STREAMING_MODEL):
        self.api_key = api_key or os.getenv("SARVAM_API_KEY")
        if not self.api_key:
            raise ValueError("SARVAM_API_KEY must be provided or set in the environment.")
        self.client = AsyncSarvamAI(api_subscription_key=self.api_key)
        self.streaming_model = model
        self.batch_model = SARVAM_STT_BATCH_MODEL

    async def transcribe(self, audio_bytes: bytes, language_code: str = "te-IN") -> str:
        """Transcribe an entire audio buffer using batch REST saaras:v3."""
        audio_file = io.BytesIO(audio_bytes)
        audio_file.name = "audio.wav"
        response = await self.client.speech_to_text.transcribe(
            file=audio_file,
            language_code=language_code,
            model=self.batch_model,
        )
        return str(response.transcript or "")

    async def stream_transcribe(
        self,
        audio_stream: AsyncIterator[bytes],
        language_code: str = "te-IN",
    ) -> AsyncIterator[STTEvent]:
        """
        Stream audio to saaras:v3-realtime via WebSocket, falling back to batch REST
        if the connection cannot be established or drops unexpectedly.
        """
        buffered_pcm = bytearray()
        try:
            async with self.client.speech_to_text_realtime_streaming.connect(
                language_code=language_code,  # type: ignore[arg-type]
                model=self.streaming_model,  # type: ignore[arg-type]
                endpointing="vad",
                sample_rate="16000",
                encoding="linear16",
            ) as ws:
                async def sender() -> None:
                    try:
                        async for chunk in audio_stream:
                            buffered_pcm.extend(chunk)
                            b64 = base64.b64encode(chunk).decode("ascii")
                            await ws.send_realtime_audio_input(RealtimeAudioInput(audio=b64))
                        await ws.send_realtime_flush(RealtimeFlush())
                        await ws.send_realtime_end(RealtimeEnd())
                    except asyncio.CancelledError:
                        pass
                    except Exception as err:
                        logger.debug("STT sender error: %s", err)

                send_task = asyncio.create_task(sender())

                try:
                    async for msg in ws:
                        msg_type = type(msg).__name__
                        if msg_type == "RealtimeTranscriptPartial":
                            yield STTEvent(
                                event_type="partial",
                                text=getattr(msg, "text", ""),
                                language=getattr(msg, "language", None),
                                is_final=False,
                            )
                        elif msg_type == "RealtimeTranscriptFinal":
                            yield STTEvent(
                                event_type="final",
                                text=getattr(msg, "text", ""),
                                language=getattr(msg, "language", None),
                                is_final=True,
                            )
                            break
                        elif msg_type == "RealtimeVadSpeechStart":
                            yield STTEvent(event_type="speech_start")
                        elif msg_type == "RealtimeVadSpeechEnd":
                            yield STTEvent(event_type="speech_end")
                        elif msg_type == "RealtimeSessionEnd":
                            break
                finally:
                    if not send_task.done():
                        send_task.cancel()
                        try:
                            await send_task
                        except asyncio.CancelledError:
                            pass

        except Exception as exc:
            logger.warning(
                "[FALLBACK] STT WebSocket streaming failed (%s: %s). Falling back to batch REST transcription.",
                type(exc).__name__,
                exc,
            )
            # Drain remaining audio stream into buffer
            async for chunk in audio_stream:
                buffered_pcm.extend(chunk)

            # Create standard WAV header for the PCM buffer (16kHz, 16-bit, Mono)
            wav_bytes = self._pcm_to_wav(bytes(buffered_pcm), sample_rate=16000)
            transcript = await self.transcribe(wav_bytes, language_code=language_code)
            yield STTEvent(
                event_type="final",
                text=transcript,
                language=language_code,
                is_final=True,
                metadata={"fallback": True},
            )

    @staticmethod
    def _pcm_to_wav(pcm_bytes: bytes, sample_rate: int = 16000) -> bytes:
        """Prepends a 44-byte standard RIFF WAV header to raw 16-bit PCM bytes."""
        import struct

        data_size = len(pcm_bytes)
        header = struct.pack(
            "<4sI4s4sIHHIIHH4sI",
            b"RIFF",
            data_size + 36,
            b"WAVE",
            b"fmt ",
            16,
            1,  # PCM format
            1,  # Mono
            sample_rate,
            sample_rate * 2,  # Byte rate (16-bit = 2 bytes)
            2,  # Block align
            16,  # Bits per sample
            b"data",
            data_size,
        )
        return header + pcm_bytes


class SarvamLLMProvider(LLMProvider):
    """
    Sarvam AI Conversational LLM provider (sarvam-105b-conversations).
    Supports token streaming via OpenAI-compatible Server-Sent Events.
    """

    def __init__(self, api_key: str | None = None, model: str = SARVAM_LLM_MODEL):
        self.api_key = api_key or os.getenv("SARVAM_API_KEY")
        if not self.api_key:
            raise ValueError("SARVAM_API_KEY must be provided or set in the environment.")
        self.client = AsyncSarvamAI(api_subscription_key=self.api_key)
        self.model = model

    async def complete(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 250,
        temperature: float = 0.3,
    ) -> str:
        """Call LLM non-streaming and return completed response."""
        response = await self.client.chat.completions(
            model=self.model,  # type: ignore[arg-type]
            messages=messages,  # type: ignore[arg-type]
            temperature=temperature,
            max_tokens=max_tokens,
            stream=False,
        )
        return response.choices[0].message.content or ""

    async def stream_complete(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 250,
        temperature: float = 0.3,
    ) -> AsyncIterator[str]:
        """Stream token deltas incrementally from the LLM."""
        response = await self.client.chat.completions(
            model=self.model,  # type: ignore[arg-type]
            messages=messages,  # type: ignore[arg-type]
            temperature=temperature,
            max_tokens=max_tokens,
            stream=True,
        )
        async for chunk in response:  # type: ignore[union-attr]
            if chunk.choices and chunk.choices[0].delta:
                content = chunk.choices[0].delta.content
                if content:
                    yield content


class SarvamTTSProvider(TTSProvider):
    """
    Sarvam AI Text-to-Speech provider (bulbul:v3).
    Supports progressive WebSocket streaming of raw 16-bit PCM chunks and REST batch fallback.
    """

    def __init__(self, api_key: str | None = None, model: str = SARVAM_TTS_MODEL):
        self.api_key = api_key or os.getenv("SARVAM_API_KEY")
        if not self.api_key:
            raise ValueError("SARVAM_API_KEY must be provided or set in the environment.")
        self.client = AsyncSarvamAI(api_subscription_key=self.api_key)
        self.model = model

    async def synthesize(
        self,
        text: str,
        language_code: str = "te-IN",
        speaker: str | None = None,
    ) -> bytes:
        """Batch synthesis to WAV audio bytes via REST."""
        selected_speaker = speaker or get_default_speaker(language_code)
        response = await self.client.text_to_speech.convert(
            text=text,
            language_code=language_code,  # type: ignore[arg-type]
            speaker=selected_speaker,  # type: ignore[arg-type]
            model=self.model,  # type: ignore[arg-type]
            output_audio_codec="wav",
        )
        if response.audios:
            return base64.b64decode(response.audios[0])
        raise RuntimeError("No audio data returned by Sarvam TTS batch API.")

    async def stream_synthesize(
        self,
        text_stream: AsyncIterator[str],
        language_code: str = "te-IN",
        speaker: str | None = None,
    ) -> AsyncIterator[bytes]:
        """
        Progressively stream text clauses into raw 16-bit linear PCM audio chunks over WebSocket.
        Falls back to batch REST if WebSocket streaming encounters an error.
        """
        selected_speaker = speaker or get_default_speaker(language_code)
        full_text_buffer: list[str] = []

        try:
            async with self.client.text_to_speech_streaming.connect(
                model=self.model,  # type: ignore[arg-type]
                send_completion_event="true",
            ) as ws:
                await ws.configure(
                    target_language_code=language_code,
                    speaker=selected_speaker,
                    output_audio_codec="linear16",
                    speech_sample_rate=22050,
                )

                async def text_sender() -> None:
                    try:
                        async for clause in text_stream:
                            if clause.strip():
                                full_text_buffer.append(clause)
                                await ws.convert(clause)
                        await ws.flush()
                    except asyncio.CancelledError:
                        pass
                    except Exception as err:
                        logger.debug("TTS text sender error: %s", err)

                sender_task = asyncio.create_task(text_sender())

                try:
                    async for msg in ws:
                        msg_type = type(msg).__name__
                        if msg_type == "AudioOutput":
                            if hasattr(msg, "data") and hasattr(msg.data, "audio"):
                                chunk = base64.b64decode(msg.data.audio)
                                yield chunk
                        elif msg_type == "EventResponse":
                            if hasattr(msg, "data") and getattr(msg.data, "event_type", None) == "final":
                                break
                finally:
                    if not sender_task.done():
                        sender_task.cancel()
                        try:
                            await sender_task
                        except asyncio.CancelledError:
                            pass

        except Exception as exc:
            logger.warning(
                "[FALLBACK] TTS WebSocket streaming failed (%s: %s). Falling back to batch REST synthesis.",
                type(exc).__name__,
                exc,
            )
            # Drain remaining text clauses
            async for clause in text_stream:
                if clause.strip():
                    full_text_buffer.append(clause)

            full_text = " ".join(full_text_buffer).strip()
            if full_text:
                wav_bytes = await self.synthesize(full_text, language_code=language_code, speaker=selected_speaker)
                # Strip 44-byte WAV header to yield linear PCM
                pcm_bytes = wav_bytes[44:] if len(wav_bytes) > 44 else wav_bytes
                yield pcm_bytes
