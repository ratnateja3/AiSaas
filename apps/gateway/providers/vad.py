import time
from typing import Any

import numpy as np


class EnergyVAD:
    """
    Adaptive Root-Mean-Square (RMS) and Zero-Crossing Rate Voice Activity Detector.
    Pure Python and NumPy - zero C++ compilation or unverified DLL dependencies.
    """

    def __init__(
        self,
        sample_rate: int = 16000,
        frame_duration_ms: int = 30,
        initial_noise_rms: float = 35.0,
        snr_threshold: float = 1.8,
        min_speech_rms: float = 80.0,
    ):
        self.sample_rate = sample_rate
        self.frame_duration_ms = frame_duration_ms
        self.frame_bytes = int(sample_rate * (frame_duration_ms / 1000.0) * 2)  # 16-bit = 2 bytes
        self.noise_rms = initial_noise_rms
        self.snr_threshold = snr_threshold
        self.min_speech_rms = min_speech_rms
        self.noise_floor_frozen: bool = False

    def freeze_adaptation(self) -> None:
        """Freezes noise floor adaptation (e.g. during agent audio playback)."""
        self.noise_floor_frozen = True

    def unfreeze_adaptation(self) -> None:
        """Resumes ambient noise floor adaptation."""
        self.noise_floor_frozen = False

    def get_metrics(self, pcm_frame: bytes) -> tuple[float, float, float, bool]:
        """
        Calculates RMS, current ambient noise floor, threshold, and speech flag.

        Returns:
            (rms, noise_rms, dynamic_threshold, is_speech)
        """
        if len(pcm_frame) < 2:
            return 0.0, self.noise_rms, self.min_speech_rms, False

        samples = np.frombuffer(pcm_frame, dtype=np.int16).astype(np.float32)
        rms = float(np.sqrt(np.mean(samples**2)))

        dynamic_threshold = max(self.noise_rms * self.snr_threshold, self.min_speech_rms)
        speech_detected = rms > dynamic_threshold

        if not self.noise_floor_frozen:
            if not speech_detected:
                # Update ambient noise floor with exponential moving average
                self.noise_rms = 0.95 * self.noise_rms + 0.05 * rms
            else:
                # Slight upward adaptation on sustained speech
                self.noise_rms = 0.995 * self.noise_rms + 0.005 * (rms * 0.1)

        return rms, self.noise_rms, dynamic_threshold, speech_detected

    def is_speech(self, pcm_frame: bytes) -> bool:
        """
        Determines whether the given 16-bit mono PCM frame contains active speech.
        """
        _, _, _, speech_detected = self.get_metrics(pcm_frame)
        return speech_detected


class VoiceActivityDetector:
    """
    Turn Detector with speech start, speech end (endpointing), and timing tracking.
    """

    def __init__(
        self,
        sample_rate: int = 16000,
        frame_duration_ms: int = 30,
        min_speech_frames: int = 3,       # ~90ms continuous speech to confirm onset
        silence_timeout_ms: int = 600,     # 600ms silence to trigger End of Speech (EOS)
        initial_noise_rms: float = 35.0,
        snr_threshold: float = 1.8,
        min_speech_rms: float = 80.0,
    ):
        self.sample_rate = sample_rate
        self.frame_duration_ms = frame_duration_ms
        self.min_speech_frames = min_speech_frames
        self.silence_timeout_ms = silence_timeout_ms

        self.vad = EnergyVAD(
            sample_rate=sample_rate,
            frame_duration_ms=frame_duration_ms,
            initial_noise_rms=initial_noise_rms,
            snr_threshold=snr_threshold,
            min_speech_rms=min_speech_rms,
        )

        # State tracking
        self.is_speaking = False
        self.consecutive_speech_frames = 0
        self.consecutive_silence_frames = 0
        self.silence_frames_for_eos = max(1, int(silence_timeout_ms / frame_duration_ms))

        # Monotonic timestamps
        self.speech_start_time: float | None = None
        self.last_speech_time: float | None = None
        self.eos_time: float | None = None

    def freeze_adaptation(self) -> None:
        """Freezes noise floor tracking in the underlying VAD."""
        self.vad.freeze_adaptation()

    def unfreeze_adaptation(self) -> None:
        """Unfreezes noise floor tracking in the underlying VAD."""
        self.vad.unfreeze_adaptation()

    def reset(self) -> None:
        """Resets detector state for the next user turn."""
        self.is_speaking = False
        self.consecutive_speech_frames = 0
        self.consecutive_silence_frames = 0
        self.speech_start_time = None
        self.last_speech_time = None
        self.eos_time = None

    def process_frame(self, pcm_frame: bytes, current_time: float | None = None) -> tuple[bool, bool]:
        """
        Processes a single audio frame.

        Returns:
            (is_active_speech, is_eos_triggered)
            - is_active_speech: True if user is currently speaking in this turn.
            - is_eos_triggered: True on the exact frame when speech has completed and silence elapsed.
        """
        now = time.monotonic() if current_time is None else current_time
        speech_in_frame = self.vad.is_speech(pcm_frame)

        if speech_in_frame:
            self.consecutive_speech_frames += 1
            self.consecutive_silence_frames = 0
            self.last_speech_time = now

            if not self.is_speaking and self.consecutive_speech_frames >= self.min_speech_frames:
                self.is_speaking = True
                self.speech_start_time = now - (self.consecutive_speech_frames * (self.frame_duration_ms / 1000.0))
                return True, False

            return self.is_speaking, False
        else:
            self.consecutive_silence_frames += 1
            self.consecutive_speech_frames = 0

            if self.is_speaking:
                if self.consecutive_silence_frames >= self.silence_frames_for_eos:
                    # End of speech triggered!
                    self.is_speaking = False
                    self.eos_time = now
                    return False, True
                return True, False

            return False, False


class BargeInController:
    """
    Monitors audio during agent playback to detect user interruptions and calculate
    exactly which portion of the assistant text was spoken before the interruption.
    """

    def __init__(
        self,
        barge_in_consecutive_frames: int = 4,  # ~120ms of speech required to trigger interruption
        sample_rate: int = 16000,
        frame_duration_ms: int = 30,
        initial_noise_rms: float = 35.0,
        snr_threshold: float = 1.8,
        min_speech_rms: float = 80.0,
    ):
        self.barge_in_consecutive_frames = barge_in_consecutive_frames
        self.vad = EnergyVAD(
            sample_rate=sample_rate,
            frame_duration_ms=frame_duration_ms,
            initial_noise_rms=initial_noise_rms,
            snr_threshold=snr_threshold,
            min_speech_rms=min_speech_rms,
        )
        self.consecutive_speech_frames = 0
        self.is_agent_speaking = False
        self.agent_speech_start_time: float | None = None
        self.spoken_clauses: list[dict[str, Any]] = []

    def freeze_adaptation(self) -> None:
        """Freezes noise floor tracking in the underlying VAD."""
        self.vad.freeze_adaptation()

    def unfreeze_adaptation(self) -> None:
        """Unfreezes noise floor tracking in the underlying VAD."""
        self.vad.unfreeze_adaptation()

    def reset(self) -> None:
        """Reset state and clear registered clauses."""
        self.is_agent_speaking = False
        self.agent_speech_start_time = None
        self.consecutive_speech_frames = 0
        self.spoken_clauses = []

    def start_agent_speech(self, start_time: float | None = None) -> None:
        """Called when assistant begins audio playback."""
        self.is_agent_speaking = True
        self.agent_speech_start_time = time.monotonic() if start_time is None else start_time
        self.consecutive_speech_frames = 0

    def stop_agent_speech(self) -> None:
        """Called when assistant playback finishes normally."""
        self.is_agent_speaking = False
        self.consecutive_speech_frames = 0

    def register_clause(self, clause_text: str, duration_seconds: float) -> None:
        """Registers a scheduled or playing clause with its expected playback duration."""
        self.spoken_clauses.append({
            "text": clause_text,
            "duration": duration_seconds,
        })

    def process_mic_frame(self, pcm_frame: bytes) -> bool:
        """
        Evaluates mic frame during agent playback.
        Returns True if a barge-in interruption is triggered.
        """
        if not self.is_agent_speaking:
            self.consecutive_speech_frames = 0
            return False

        if self.vad.is_speech(pcm_frame):
            self.consecutive_speech_frames += 1
            if self.consecutive_speech_frames >= self.barge_in_consecutive_frames:
                # Interruption confirmed!
                self.is_agent_speaking = False
                return True
        else:
            self.consecutive_speech_frames = max(0, self.consecutive_speech_frames - 1)

        return False

    def get_spoken_text_on_interruption(self, interrupt_time: float | None = None) -> str:
        """
        Calculates the text actually spoken by the agent up to the moment of interruption.
        Avoids storing full unuttered sentences in conversation history.
        """
        if not self.agent_speech_start_time or not self.spoken_clauses:
            return ""

        now = time.monotonic() if interrupt_time is None else interrupt_time
        elapsed_playback = max(0.0, now - self.agent_speech_start_time)

        spoken_accumulated: list[str] = []
        cumulative_duration = 0.0

        for clause in self.spoken_clauses:
            text = clause["text"]
            dur = clause["duration"]

            if cumulative_duration + dur <= elapsed_playback:
                # Fully spoken clause
                spoken_accumulated.append(text)
                cumulative_duration += dur
            else:
                # Partially spoken clause: estimate proportion of words spoken
                fraction = max(0.0, (elapsed_playback - cumulative_duration) / max(0.05, dur))
                words = text.split()
                if words:
                    num_words = max(1, min(len(words), int(len(words) * fraction)))
                    partial_text = " ".join(words[:num_words])
                    spoken_accumulated.append(partial_text)
                break

        return " ".join(spoken_accumulated).strip()
