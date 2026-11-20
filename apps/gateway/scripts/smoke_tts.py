import argparse
import asyncio
import os
import struct
import sys
import time
from pathlib import Path

# UTF-8 Console Configuration for Windows
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")
if sys.stderr.encoding and sys.stderr.encoding.lower() != "utf-8":
    sys.stderr.reconfigure(encoding="utf-8")

# Add repo root to pythonpath
repo_root = Path(__file__).resolve().parents[3]
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

from apps.gateway.providers.sarvam import (  # noqa: E402
    DEFAULT_SPEAKERS,
    SARVAM_TTS_MODEL,
    SarvamTTSProvider,
    get_default_speaker,
)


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


SAMPLE_TEXTS = {
    "te-IN": "నమస్కారం! ఇది సర్వం ఏఐ టెక్స్ట్ టు స్పీచ్ పరీక్ష.",
    "hi-IN": "नमस्ते! यह सर्वम एआई टेक्स्ट टू स्पीच का परीक्षण है।",
    "ta-IN": "வணக்கம்! இது சர்வம் ஏஐ உரையிலிருந்து பேச்சு சோதனை.",
    "kn-IN": "ನಮಸ್ಕಾರ! ಇದು ಸರ್ವಮ್ ಎಐ ಪಠ್ಯದಿಂದ ಭಾಷಣ ಪರೀಕ್ಷೆ.",
    "bn-IN": "নমস্কার! এটি সর্বম এআই টেক্সট টু স্পিচ পরীক্ষা।",
    "en-IN": "Hello! This is a Sarvam AI text to speech verification test.",
}


def pcm_to_wav(pcm_bytes: bytes, sample_rate: int = 22050) -> bytes:
    """Pack 16-bit linear PCM into a standard WAV container."""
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


async def main() -> None:
    parser = argparse.ArgumentParser(description="Smoke test for Sarvam TTS provider.")
    parser.add_argument("--lang", default=os.getenv("SARVAM_VOICE_LANGUAGE", "te-IN"), help="Language code (e.g. te-IN, hi-IN)")
    parser.add_argument("--speaker", default=None, help="Speaker voice name (e.g. kavitha, aditya)")
    parser.add_argument("--model", default=SARVAM_TTS_MODEL, help="TTS Model name")
    parser.add_argument("--out", default="smoke_tts_output.wav", help="Output WAV file name")
    args = parser.parse_args()

    load_env()
    api_key = os.getenv("SARVAM_API_KEY")
    if not api_key:
        print("[ERROR] SARVAM_API_KEY not found in environment or .env file.", file=sys.stderr)
        sys.exit(1)

    speaker = args.speaker or get_default_speaker(args.lang)
    text = SAMPLE_TEXTS.get(args.lang, SAMPLE_TEXTS["te-IN"])

    print("=" * 65)
    print("  Sarvam Text-to-Speech (TTS) Smoke Test")
    print("=" * 65)
    print(f"  Model:            {args.model}")
    print(f"  Language:         {args.lang}")
    print(f"  Speaker Voice:    {speaker} (default for {args.lang}: {DEFAULT_SPEAKERS.get(args.lang, 'aditya')})")
    print("  WS Endpoint:      wss://api.sarvam.ai/text-to-speech/ws")
    print("  REST Endpoint:    https://api.sarvam.ai/text-to-speech")
    print("  Streaming Engine: sarvamai SDK (websockets linear16 PCM stream)")
    print(f"  Input Text:       \"{text}\"")
    print("-" * 65)

    try:
        provider = SarvamTTSProvider(api_key=api_key, model=args.model)

        # 1. Test WebSocket Streaming TTS
        print("\n[1/2] Testing WebSocket Streaming TTS (linear16 PCM)...")

        async def text_generator():
            yield text

        t0 = time.monotonic()
        first_byte_time = None
        pcm_chunks = []

        async for chunk in provider.stream_synthesize(text_generator(), language_code=args.lang, speaker=speaker):
            if first_byte_time is None:
                first_byte_time = time.monotonic()
            pcm_chunks.append(chunk)

        total_pcm = b"".join(pcm_chunks)
        t_ws_end = time.monotonic()

        ttfab_ms = (first_byte_time - t0) * 1000 if first_byte_time else 0
        total_ws_ms = (t_ws_end - t0) * 1000

        if not total_pcm:
            raise RuntimeError("Streaming WebSocket returned 0 audio bytes.")

        print(f"  [OK] Streaming succeeded! Received {len(pcm_chunks)} chunks ({len(total_pcm)} bytes PCM).")
        print(f"  [METRICS] Time to First Audio Byte (TTFAB): {ttfab_ms:.1f} ms | Total streaming time: {total_ws_ms:.1f} ms")

        # Save streamed output
        wav_from_pcm = pcm_to_wav(total_pcm, sample_rate=22050)
        with open(args.out, "wb") as f:
            f.write(wav_from_pcm)
        print(f"  [OK] Saved streaming audio to: {args.out} ({len(wav_from_pcm)} bytes)")

        # 2. Test Batch REST TTS
        print("\n[2/2] Testing Batch REST TTS (bulbul:v3 WAV)...")
        t_batch_start = time.monotonic()
        batch_wav = await provider.synthesize(text=text, language_code=args.lang, speaker=speaker)
        t_batch_ms = (time.monotonic() - t_batch_start) * 1000

        print(f"  [OK] Batch synthesis succeeded in {t_batch_ms:.1f} ms ({len(batch_wav)} bytes WAV).")

        print("\n" + "=" * 65)
        print(f"  VERIFICATION RESULT: Model '{args.model}' & Speaker '{speaker}' PASSED!")
        print("=" * 65)

    except Exception as e:
        print(f"\n[ERROR] TTS Smoke Test FAILED: {type(e).__name__}: {e}", file=sys.stderr)
        print(f"[HELP] Check if language '{args.lang}' or speaker '{speaker}' is valid.", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
