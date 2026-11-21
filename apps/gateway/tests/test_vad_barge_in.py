import numpy as np

from apps.gateway.providers.vad import BargeInController, EnergyVAD, VoiceActivityDetector


def make_pcm_frame(amplitude: float, duration_ms: int = 30, sample_rate: int = 16000) -> bytes:
    """Helper to generate a 16-bit mono PCM sine wave frame."""
    num_samples = int(sample_rate * (duration_ms / 1000.0))
    if amplitude == 0:
        return np.zeros(num_samples, dtype=np.int16).tobytes()

    t = np.linspace(0, duration_ms / 1000.0, num_samples, endpoint=False)
    # 440 Hz tone
    wave = (amplitude * np.sin(2 * np.pi * 440 * t)).astype(np.int16)
    return wave.tobytes()


def test_energy_vad_silence_and_speech():
    vad = EnergyVAD(sample_rate=16000, frame_duration_ms=30)

    silence = make_pcm_frame(amplitude=0)
    assert not vad.is_speech(silence)

    # Low ambient background noise (e.g. amplitude 50)
    low_noise = make_pcm_frame(amplitude=50)
    assert not vad.is_speech(low_noise)

    # Active clear speech tone (e.g. amplitude 3000)
    loud_speech = make_pcm_frame(amplitude=3000)
    assert vad.is_speech(loud_speech)


def test_energy_vad_freeze_noise_floor():
    vad = EnergyVAD(sample_rate=16000, frame_duration_ms=30, initial_noise_rms=35.0)

    # In un-frozen mode, silence lowers/adapts the noise floor
    silence = make_pcm_frame(amplitude=0)
    vad.get_metrics(silence)
    assert vad.noise_rms != 35.0  # Adapts down towards 0

    # Freeze adaptation
    vad.noise_rms = 40.0
    vad.freeze_adaptation()
    assert vad.noise_floor_frozen is True

    # Process multiple loud frames while frozen
    loud = make_pcm_frame(amplitude=3500)
    for _ in range(10):
        vad.get_metrics(loud)
    assert vad.noise_rms == 40.0  # Must not change while frozen!

    # Process multiple silence frames while frozen
    for _ in range(10):
        vad.get_metrics(silence)
    assert vad.noise_rms == 40.0  # Must not change while frozen!

    # Unfreeze and verify it adapts again
    vad.unfreeze_adaptation()
    assert vad.noise_floor_frozen is False
    vad.get_metrics(silence)
    assert vad.noise_rms < 40.0


def test_voice_activity_detector_onset_and_eos():
    # 30ms frames, min_speech_frames=3 (~90ms), silence_timeout_ms=120ms (4 frames)
    detector = VoiceActivityDetector(
        sample_rate=16000,
        frame_duration_ms=30,
        min_speech_frames=3,
        silence_timeout_ms=120,
    )

    silence = make_pcm_frame(amplitude=0)
    speech = make_pcm_frame(amplitude=4000)

    t = 1000.0

    # 1. Start in silence
    is_speaking, is_eos = detector.process_frame(silence, current_time=t)
    assert not is_speaking and not is_eos

    # 2. User starts speaking (frame 1, 2, 3)
    t += 0.03
    detector.process_frame(speech, current_time=t)
    t += 0.03
    detector.process_frame(speech, current_time=t)
    t += 0.03
    is_speaking, is_eos = detector.process_frame(speech, current_time=t)
    assert is_speaking
    assert not is_eos
    assert detector.speech_start_time is not None
    assert detector.last_speech_time == t

    # 3. User stops speaking -> silence frames
    t += 0.03
    is_speaking, is_eos = detector.process_frame(silence, current_time=t)
    assert is_speaking and not is_eos  # Waiting for silence timeout

    t += 0.03
    is_speaking, is_eos = detector.process_frame(silence, current_time=t)
    assert is_speaking and not is_eos

    t += 0.03
    is_speaking, is_eos = detector.process_frame(silence, current_time=t)
    assert is_speaking and not is_eos

    # Frame 4 of silence: triggers EOS!
    t += 0.03
    is_speaking, is_eos = detector.process_frame(silence, current_time=t)
    assert not is_speaking
    assert is_eos
    assert detector.eos_time == t
    assert detector.eos_time > detector.last_speech_time


def test_voice_activity_detector_400ms_silence_and_pauses():
    """Verify that a 400ms silence timeout preserves short pauses (e.g. 300ms) but triggers at >=400ms."""
    detector = VoiceActivityDetector(
        sample_rate=16000,
        frame_duration_ms=30,
        min_speech_frames=3,
        silence_timeout_ms=400,
    )
    # 400ms // 30ms = 13 frames for EOS
    assert detector.silence_frames_for_eos == 13

    silence = make_pcm_frame(amplitude=0)
    speech = make_pcm_frame(amplitude=4000)
    t = 2000.0

    # User speaks 3 frames to trigger speech onset
    for _ in range(3):
        t += 0.03
        is_speaking, is_eos = detector.process_frame(speech, current_time=t)
    assert is_speaking and not is_eos

    # User pauses for 300ms (10 frames) - must NOT cut off!
    for _ in range(10):
        t += 0.03
        is_speaking, is_eos = detector.process_frame(silence, current_time=t)
        assert is_speaking and not is_eos, "Short 300ms pause should not trigger EOS at 400ms timeout"

    # User continues speaking
    for _ in range(3):
        t += 0.03
        is_speaking, is_eos = detector.process_frame(speech, current_time=t)
    assert is_speaking and not is_eos

    # User now stops speaking for 13 frames (390ms-400ms) -> triggers EOS!
    for i in range(12):
        t += 0.03
        is_speaking, is_eos = detector.process_frame(silence, current_time=t)
        assert is_speaking and not is_eos, f"Premature EOS at frame {i+1}"

    # Frame 13 of silence triggers EOS
    t += 0.03
    is_speaking, is_eos = detector.process_frame(silence, current_time=t)
    assert not is_speaking and is_eos


def test_barge_in_controller_detection_and_text_truncation():
    controller = BargeInController(barge_in_consecutive_frames=3, sample_rate=16000, frame_duration_ms=30)

    # Register 2 clauses:
    # Clause 1: "నమస్కారం! మా సేవలకు స్వాగతం." (duration 2.0s)
    # Clause 2: "నేను మీకు ఎలా సహాయపడగలను?" (duration 2.0s)
    controller.register_clause("నమస్కారం! మా సేవలకు స్వాగతం.", 2.0)
    controller.register_clause("నేను మీకు ఎలా సహాయపడగలను?", 2.0)

    controller.start_agent_speech()
    controller.agent_speech_start_time = 1000.0

    speech_frame = make_pcm_frame(amplitude=4000)

    # Frame 1 of user speaking
    assert not controller.process_mic_frame(speech_frame)
    # Frame 2
    assert not controller.process_mic_frame(speech_frame)
    # Frame 3 -> Barge-in triggered!
    assert controller.process_mic_frame(speech_frame)

    # Say interruption happened at t = 1001.0s (1.0s into the 4.0s total audio)
    # Only part of clause 1 was spoken (approx 50% of words)
    spoken_text = controller.get_spoken_text_on_interruption(interrupt_time=1001.0)
    assert len(spoken_text) > 0
    # Clause 2 was never started, so it must NOT be in the spoken text!
    assert "సహాయపడగలను" not in spoken_text

    # If interruption happened at t = 1002.5s (Clause 1 finished + 0.5s of clause 2)
    spoken_text_later = controller.get_spoken_text_on_interruption(interrupt_time=1002.5)
    assert "నమస్కారం! మా సేవలకు స్వాగతం." in spoken_text_later
    assert len(spoken_text_later) > len("నమస్కారం! మా సేవలకు స్వాగతం.")
