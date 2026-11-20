from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any


@dataclass
class STTEvent:
    """Represents a speech-to-text event from a provider."""

    event_type: str  # "partial", "final", "speech_start", "speech_end"
    text: str = ""
    language: str | None = None
    is_final: bool = False
    metadata: dict[str, Any] | None = None


class STTProvider(ABC):
    """Abstract interface for Speech-to-Text providers."""

    @abstractmethod
    async def transcribe(self, audio_bytes: bytes, language_code: str = "te-IN") -> str:
        """Transcribe an entire audio buffer (batch mode)."""
        pass

    @abstractmethod
    def stream_transcribe(
        self,
        audio_stream: AsyncIterator[bytes],
        language_code: str = "te-IN",
    ) -> AsyncIterator[STTEvent]:
        """Stream audio chunks to STT and yield transcription events."""
        pass


class LLMProvider(ABC):
    """Abstract interface for Conversational Large Language Model providers."""

    @abstractmethod
    async def complete(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 250,
        temperature: float = 0.3,
    ) -> str:
        """Generate a complete text response from the model."""
        pass

    @abstractmethod
    def stream_complete(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 250,
        temperature: float = 0.3,
    ) -> AsyncIterator[str]:
        """Stream token deltas incrementally from the model."""
        pass


class TTSProvider(ABC):
    """Abstract interface for Text-to-Speech providers."""

    @abstractmethod
    async def synthesize(
        self,
        text: str,
        language_code: str = "te-IN",
        speaker: str | None = None,
    ) -> bytes:
        """Synthesize text into complete audio bytes (WAV/PCM)."""
        pass

    @abstractmethod
    def stream_synthesize(
        self,
        text_stream: AsyncIterator[str],
        language_code: str = "te-IN",
        speaker: str | None = None,
    ) -> AsyncIterator[bytes]:
        """Progressively synthesize streamed text clauses into raw audio chunks."""
        pass
