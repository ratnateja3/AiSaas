import argparse
import asyncio
import os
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
    SARVAM_STT_BATCH_MODEL,
    SARVAM_STT_STREAMING_MODEL,
    SarvamSTTProvider,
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


async def ensure_sample_audio(api_key: str, lang: str) -> bytes:
    """Provides a sample WAV audio buffer in the target language."""
    sample_file = Path(f"sample_{lang}.wav")
    if sample_file.exists():
        return sample_file.read_bytes()

    fallback_telugu = Path("telugu_sample.wav")
    if fallback_telugu.exists() and lang == "te-IN":
        return fallback_telugu.read_bytes()

    print(f"  [INFO] Generating a quick sample WAV in {lang} via TTS for STT verification...")
    tts = SarvamTTSProvider(api_key=api_key)
    sample_text = "నమస్కారం! ఇది సర్వం ఏఐ స్పీచ్ టు టెక్స్ట్ పరీక్ష." if lang == "te-IN" else "नमस्ते! यह सर्वम एआई स्पीच टू टेक्स्ट का परीक्षण है।"
    speaker = get_default_speaker(lang)
    wav_bytes = await tts.synthesize(text=sample_text, language_code=lang, speaker=speaker)
    with open(sample_file, "wb") as f:
        f.write(wav_bytes)
    return wav_bytes


async def main() -> None:
    parser = argparse.ArgumentParser(description="Smoke test for Sarvam STT provider.")
    parser.add_argument("--lang", default=os.getenv("SARVAM_VOICE_LANGUAGE", "te-IN"), help="Language code (e.g. te-IN, hi-IN)")
    parser.add_argument("--file", default=None, help="Path to input WAV audio file")
    parser.add_argument("--model", default=SARVAM_STT_STREAMING_MODEL, help="STT Streaming Model name")
    args = parser.parse_args()

    load_env()
    api_key = os.getenv("SARVAM_API_KEY")
    if not api_key:
        print("[ERROR] SARVAM_API_KEY not found in environment or .env file.", file=sys.stderr)
        sys.exit(1)

    print("=" * 65)
    print("  Sarvam Speech-to-Text (STT) Smoke Test")
    print("=" * 65)
    print(f"  Streaming Model:  {args.model}")
    print(f"  Batch Model:      {SARVAM_STT_BATCH_MODEL}")
    print(f"  Language:         {args.lang}")
    print("  WS Endpoint:      wss://api.sarvam.ai/speech-to-text-realtime/ws")
    print("  REST Endpoint:    https://api.sarvam.ai/speech-to-text")
    print("  Streaming Engine: sarvamai SDK (websockets audio chunks + VAD events)")
    print("-" * 65)

    try:
        provider = SarvamSTTProvider(api_key=api_key, model=args.model)

        if args.file:
            audio_bytes = Path(args.file).read_bytes()
            print(f"  Loaded custom audio file: {args.file} ({len(audio_bytes)} bytes)")
        else:
            audio_bytes = await ensure_sample_audio(api_key, args.lang)
            print(f"  Using test audio buffer ({len(audio_bytes)} bytes)")

        # Extract PCM bytes (strip WAV header) and append trailing silence to trigger VAD EOS
        pcm_bytes = audio_bytes[44:] if len(audio_bytes) > 44 else audio_bytes
        # 16000 samples/sec * 2 bytes * 0.8s = 25600 bytes silence
        streamable_pcm = pcm_bytes + b"\x00" * 25600

        # 1. Test WebSocket Streaming STT
        print("\n[1/2] Testing WebSocket Real-Time Streaming STT...")

        async def pcm_chunk_generator():
            chunk_size = 3200  # 100ms at 16kHz 16-bit mono
            for i in range(0, len(streamable_pcm), chunk_size):
                yield streamable_pcm[i : i + chunk_size]
                await asyncio.sleep(0.04)  # Simulate real-time streaming pace

        t0 = time.monotonic()
        first_partial_time = None
        partials = []

        async for event in provider.stream_transcribe(pcm_chunk_generator(), language_code=args.lang):
            if event.event_type == "partial":
                if first_partial_time is None:
                    first_partial_time = time.monotonic()
                partials.append(event.text)
                print(f"    [Partial] {event.text}")
            elif event.event_type == "final":
                print(f"    [FINAL] \"{event.text}\" (lang: {event.language})")
                break

        t_ws_end = time.monotonic()
        ttfp_ms = (first_partial_time - t0) * 1000 if first_partial_time else 0
        total_ws_ms = (t_ws_end - t0) * 1000

        print(f"  [OK] Realtime STT Succeeded! Emitted {len(partials)} partials.")
        print(f"  [METRICS] Time to First Partial: {ttfp_ms:.1f} ms | Total Turnaround: {total_ws_ms:.1f} ms")

        # 2. Test Batch REST STT
        print(f"\n[2/2] Testing Batch REST STT ({SARVAM_STT_BATCH_MODEL})...")
        t_batch_start = time.monotonic()
        batch_transcript = await provider.transcribe(audio_bytes, language_code=args.lang)
        t_batch_ms = (time.monotonic() - t_batch_start) * 1000

        print(f"  [OK] Batch STT Succeeded in {t_batch_ms:.1f} ms.")
        print(f"  Batch Transcript: \"{batch_transcript}\"")

        print("\n" + "=" * 65)
        print(f"  VERIFICATION RESULT: STT Models '{args.model}' & '{SARVAM_STT_BATCH_MODEL}' PASSED!")
        print("=" * 65)

    except Exception as e:
        print(f"\n[ERROR] STT Smoke Test FAILED: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
