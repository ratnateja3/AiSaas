"""Audio codec conversion and high-quality resampling utilities.

Provides:
- G.711 mu-law decoding and encoding with vectorized precomputed lookup tables (PEP 594 compliant, no audioop dependency).
- Anti-aliasing low-pass polyphase/windowed-sinc FIR resampling for rate conversion between telephony (8 kHz) and models (16 kHz / 22.05 kHz).
"""

from functools import lru_cache

import numpy as np


def _build_mulaw_tables() -> tuple[np.ndarray, np.ndarray]:
    """Precomputes ITU-T G.711 mu-law decode (256) and encode (65536) lookup tables."""
    bias = 0x84
    clip = 32635

    # 1. Decode table: 256 mu-law bytes -> signed 16-bit PCM
    decode_table = np.zeros(256, dtype=np.int16)
    for i in range(256):
        val = ~i & 0xFF
        sign = val & 0x80
        exponent = (val >> 4) & 0x07
        mantissa = val & 0x0F
        sample = ((mantissa << 3) + bias) << exponent
        sample -= bias
        decode_table[i] = -sample if sign else sample

    # 2. Encode table: 65536 signed 16-bit PCM values (offset by +32768) -> mu-law byte
    encode_table = np.zeros(65536, dtype=np.uint8)

    def _linear_to_mulaw(sample: int) -> int:
        sign = 0
        if sample < 0:
            sign = 0x80
            sample = -sample
        if sample > clip:
            sample = clip
        sample += bias

        exponent = 7
        mask = 0x4000
        while (sample & mask) == 0 and exponent > 0:
            exponent -= 1
            mask >>= 1

        mantissa = (sample >> (exponent + 3)) & 0x0F
        return (~(sign | (exponent << 4) | mantissa)) & 0xFF

    for p in range(-32768, 32768):
        encode_table[p + 32768] = _linear_to_mulaw(p)

    return decode_table, encode_table


_MULAW_DECODE, _MULAW_ENCODE = _build_mulaw_tables()


def mulaw_decode(mulaw_bytes: bytes) -> bytes:
    """Decodes 8-bit G.711 mu-law bytes into 16-bit linear PCM bytes."""
    if not mulaw_bytes:
        return b""
    indices = np.frombuffer(mulaw_bytes, dtype=np.uint8)
    pcm_samples = _MULAW_DECODE[indices]
    return pcm_samples.tobytes()


def mulaw_encode(pcm_bytes: bytes) -> bytes:
    """Encodes 16-bit linear PCM bytes into 8-bit G.711 mu-law bytes."""
    if not pcm_bytes:
        return b""
    samples = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.int32)
    indices = (samples + 32768).astype(np.uint32)
    return _MULAW_ENCODE[indices].tobytes()


@lru_cache(maxsize=16)
def _get_fir_filter(orig_sr: int, target_sr: int, num_taps: int = 65) -> np.ndarray:
    """Designs an anti-aliasing low-pass FIR filter using a Kaiser window."""
    cutoff = min(orig_sr, target_sr) * 0.45
    n = np.arange(num_taps) - (num_taps - 1) / 2.0
    norm_cutoff = cutoff / orig_sr
    h = np.sinc(2.0 * norm_cutoff * n) * np.kaiser(num_taps, beta=5.5)
    normalized = h / np.sum(h)
    return np.asarray(normalized, dtype=np.float32)


def resample_pcm(pcm_bytes: bytes, orig_sr: int, target_sr: int) -> bytes:
    """
    Resamples 16-bit linear PCM bytes between sample rates with anti-aliasing filtering.
    Preserves amplitude and eliminates high-frequency folding artifacts.
    """
    if orig_sr == target_sr or not pcm_bytes:
        return pcm_bytes

    samples = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32)
    num_samples = len(samples)
    if num_samples == 0:
        return b""

    target_num_samples = int(round(num_samples * target_sr / orig_sr))
    if target_num_samples == 0:
        return b""

    # Apply anti-aliasing low-pass filter if downsampling
    if target_sr < orig_sr:
        fir = _get_fir_filter(orig_sr, target_sr)
        filtered = np.convolve(samples, fir, mode="same")
    else:
        filtered = samples

    # Interpolate to target time points
    t_orig = np.arange(num_samples) / orig_sr
    t_target = np.arange(target_num_samples) / target_sr
    resampled = np.interp(t_target, t_orig, filtered)

    # Clamp and cast back to int16 PCM
    resampled_int16 = np.clip(np.round(resampled), -32768, 32767).astype(np.int16)
    return resampled_int16.tobytes()


def mulaw_to_pcm16(mulaw_bytes: bytes, target_sr: int = 16000, orig_sr: int = 8000) -> bytes:
    """Convenience helper: decodes mu-law audio and resamples to target PCM rate."""
    pcm = mulaw_decode(mulaw_bytes)
    if orig_sr != target_sr:
        return resample_pcm(pcm, orig_sr, target_sr)
    return pcm


def pcm16_to_mulaw(pcm_bytes: bytes, orig_sr: int = 22050, target_sr: int = 8000) -> bytes:
    """Convenience helper: resamples linear PCM to 8 kHz and encodes to mu-law."""
    if orig_sr != target_sr:
        pcm_bytes = resample_pcm(pcm_bytes, orig_sr, target_sr)
    return mulaw_encode(pcm_bytes)
