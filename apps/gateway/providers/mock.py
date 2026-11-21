import asyncio
from collections.abc import AsyncIterator

import numpy as np

from apps.gateway.providers.base import LLMProvider, STTEvent, STTProvider, TTSProvider


class MockSTTProvider(STTProvider):
    """Zero-cost mock STT provider for deterministic offline testing."""

    def __init__(self, response_text: str = "నమస్కారం, నాకు సహాయం కావాలి."):
        self.response_text = response_text

    async def transcribe(self, audio_bytes: bytes, language_code: str = "te-IN") -> str:
        return self.response_text

    async def stream_transcribe(
        self,
        audio_stream: AsyncIterator[bytes],
        language_code: str = "te-IN",
    ) -> AsyncIterator[STTEvent]:
        # Consume incoming audio chunks
        chunk_count = 0
        async for _chunk in audio_stream:
            chunk_count += 1
            if chunk_count == 2:
                yield STTEvent(event_type="speech_start")
            elif chunk_count == 4:
                yield STTEvent(event_type="partial", text="నమస్కారం")
            elif chunk_count >= 8:
                break

        yield STTEvent(
            event_type="final",
            text=self.response_text,
            is_final=True,
            language=language_code,
        )
        yield STTEvent(event_type="speech_end")


class MockLLMProvider(LLMProvider):
    """Zero-cost mock LLM provider yielding simulated tokens incrementally."""

    def __init__(self, response_text: str = "నమస్కారం! నేను మీకు ఎలా సహాయపడగలను?"):
        self.response_text = response_text

    async def complete(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 250,
        temperature: float = 0.3,
    ) -> str:
        return self.response_text

    async def stream_complete(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 250,
        temperature: float = 0.3,
    ) -> AsyncIterator[str]:
        words = self.response_text.split(" ")
        for word in words:
            await asyncio.sleep(0.01)
            yield word + " "


class MockTTSProvider(TTSProvider):
    """Zero-cost mock TTS provider generating PCM audio chunks."""

    def __init__(self, sample_rate: int = 8000):
        self.sample_rate = sample_rate

    def _generate_tone(self, duration_s: float = 0.2, freq: float = 440.0) -> bytes:
        t = np.linspace(0, duration_s, int(self.sample_rate * duration_s), endpoint=False)
        pcm = (np.sin(2 * np.pi * freq * t) * 8000).astype(np.int16)
        return pcm.tobytes()

    async def synthesize(
        self,
        text: str,
        language_code: str = "te-IN",
        speaker: str | None = None,
    ) -> bytes:
        return self._generate_tone(duration_s=0.2)

    async def stream_synthesize(
        self,
        text_stream: AsyncIterator[str],
        language_code: str = "te-IN",
        speaker: str | None = None,
    ) -> AsyncIterator[bytes]:
        async for chunk_text in text_stream:
            if chunk_text.strip():
                # Yield 2 small audio chunks per text token
                yield self._generate_tone(duration_s=0.06, freq=440.0)
                await asyncio.sleep(0.01)
                yield self._generate_tone(duration_s=0.06, freq=550.0)
