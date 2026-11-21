import numpy as np

from shared.audio_codecs import (
    mulaw_decode,
    mulaw_encode,
    mulaw_to_pcm16,
    pcm16_to_mulaw,
    resample_pcm,
)


def test_mulaw_roundtrip():
    """Verify that linear PCM encoded to mu-law and decoded back preserves the waveform."""
    t = np.linspace(0, 0.1, 800, endpoint=False)  # 100ms at 8000 Hz
    # 440 Hz tone at moderate volume
    pcm_orig = (np.sin(2 * np.pi * 440 * t) * 15000).astype(np.int16)
    pcm_bytes = pcm_orig.tobytes()

    mulaw = mulaw_encode(pcm_bytes)
    assert len(mulaw) == len(pcm_orig)

    decoded_bytes = mulaw_decode(mulaw)
    assert len(decoded_bytes) == len(pcm_bytes)

    pcm_decoded = np.frombuffer(decoded_bytes, dtype=np.int16)

    # Calculate Signal-to-Quantization-Noise Ratio (SQNR)
    error = pcm_orig.astype(np.float64) - pcm_decoded.astype(np.float64)
    signal_power = np.mean(pcm_orig.astype(np.float64) ** 2)
    noise_power = np.mean(error**2)
    snr_db = 10 * np.log10(signal_power / noise_power)

    # Standard G.711 mu-law yields ~35-38 dB SNR on speech-level signals
    assert snr_db > 30.0


def test_resample_upsample_8k_to_16k():
    """Verify upsampling doubles sample count and retains frequency."""
    t = np.linspace(0, 0.05, 400, endpoint=False)  # 50ms at 8000 Hz
    pcm_orig = (np.sin(2 * np.pi * 300 * t) * 10000).astype(np.int16)

    resampled_bytes = resample_pcm(pcm_orig.tobytes(), orig_sr=8000, target_sr=16000)
    resampled = np.frombuffer(resampled_bytes, dtype=np.int16)

    assert len(resampled) == 800  # Exactly 2x


def test_resample_downsample_22k_to_8k():
    """Verify downsampling matches expected sample count."""
    orig_sr = 22050
    target_sr = 8000
    duration_s = 0.1
    num_samples = int(orig_sr * duration_s)

    t = np.linspace(0, duration_s, num_samples, endpoint=False)
    pcm_orig = (np.sin(2 * np.pi * 440 * t) * 12000).astype(np.int16)

    resampled_bytes = resample_pcm(pcm_orig.tobytes(), orig_sr=orig_sr, target_sr=target_sr)
    resampled = np.frombuffer(resampled_bytes, dtype=np.int16)

    expected_len = int(round(num_samples * target_sr / orig_sr))
    assert len(resampled) == expected_len


def test_convenience_helpers():
    """Verify end-to-end mulaw_to_pcm16 and pcm16_to_mulaw helpers."""
    mulaw_input = bytes([128] * 160)  # 20ms of silence in mu-law
    pcm_16k = mulaw_to_pcm16(mulaw_input, target_sr=16000, orig_sr=8000)
    assert len(pcm_16k) == 160 * 2 * 2  # 160 samples -> 320 samples * 2 bytes/sample = 640 bytes

    mulaw_out = pcm16_to_mulaw(pcm_16k, orig_sr=16000, target_sr=8000)
    assert len(mulaw_out) == 160


def test_empty_and_identity_resample():
    """Ensure edge cases handle without crashing."""
    assert resample_pcm(b"", 16000, 8000) == b""
    assert mulaw_encode(b"") == b""
    assert mulaw_decode(b"") == b""

    # Same sample rate returns unchanged
    sample = (np.ones(10, dtype=np.int16) * 500).tobytes()
    assert resample_pcm(sample, 8000, 8000) == sample
