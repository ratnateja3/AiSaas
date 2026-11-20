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

from apps.gateway.providers.sarvam import SARVAM_LLM_MODEL, SarvamLLMProvider  # noqa: E402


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


SAMPLE_PROMPTS = {
    "te-IN": "నమస్కారం! మీ గురించి మరియు మీరు అందించే సేవల గురించి క్లుప్తంగా చెప్పండి.",
    "hi-IN": "नमस्ते! अपने बारे में और अपनी सेवाओं के बारे में संक्षेप में बताएं।",
    "ta-IN": "வணக்கம்! உங்களைப் பற்றியும் உங்கள் சேவைகளைப் பற்றியும் சுருக்கமாகக் கூறுங்கள்.",
    "kn-IN": "ನಮಸ್ಕಾರ! ನಿಮ್ಮ ಬಗ್ಗೆ ಮತ್ತು ನಿಮ್ಮ ಸೇವೆಗಳ ಬಗ್ಗೆ ಸಂಕ್ಷಿಪ್ತವಾಗಿ ತಿಳಿಸಿ.",
    "bn-IN": "নমস্কার! আপনার সম্পর্কে এবং আপনার সেবা সম্পর্কে সংক্ষেপে বলুন।",
    "en-IN": "Hello! Please briefly introduce yourself and the services you provide.",
}


async def main() -> None:
    parser = argparse.ArgumentParser(description="Smoke test for Sarvam LLM conversational provider.")
    parser.add_argument("--lang", default=os.getenv("SARVAM_VOICE_LANGUAGE", "te-IN"), help="Language code (e.g. te-IN, hi-IN)")
    parser.add_argument("--model", default=SARVAM_LLM_MODEL, help="Model name")
    parser.add_argument("--prompt", default=None, help="Custom test prompt")
    args = parser.parse_args()

    load_env()
    api_key = os.getenv("SARVAM_API_KEY")
    if not api_key:
        print("[ERROR] SARVAM_API_KEY not found in environment or .env file.", file=sys.stderr)
        sys.exit(1)

    prompt = args.prompt or SAMPLE_PROMPTS.get(args.lang, SAMPLE_PROMPTS["te-IN"])

    print("=" * 65)
    print("  Sarvam LLM Smoke Test")
    print("=" * 65)
    print(f"  Model:            {args.model}")
    print("  Endpoint:         https://api.sarvam.ai/v1/chat/completions")
    print(f"  Language:         {args.lang}")
    print("  Streaming Engine: sarvamai SDK (OpenAI-compatible SSE stream)")
    print(f"  Input Prompt:     \"{prompt}\"")
    print("-" * 65)

    try:
        provider = SarvamLLMProvider(api_key=api_key, model=args.model)

        messages = [
            {
                "role": "system",
                "content": "You are a professional B2B customer support voice agent. Keep answers natural, polite, and under 2-3 sentences.",
            },
            {
                "role": "user",
                "content": prompt,
            },
        ]

        print("\n[1/2] Testing Streaming LLM Response...")
        t0 = time.monotonic()
        first_token_time = None
        tokens = []

        async for token in provider.stream_complete(messages=messages, max_tokens=150):
            if first_token_time is None:
                first_token_time = time.monotonic()
            tokens.append(token)
            print(token, end="", flush=True)

        t_end = time.monotonic()
        print("\n")

        ttft_ms = (first_token_time - t0) * 1000 if first_token_time else 0
        total_time_ms = (t_end - t0) * 1000

        print(f"  [OK] Streaming succeeded! Received {len(tokens)} chunks ({sum(len(t) for t in tokens)} chars).")
        print(f"  [METRICS] Time to First Token (TTFT): {ttft_ms:.1f} ms | Total time: {total_time_ms:.1f} ms")

        print("\n[2/2] Testing Non-Streaming Completion...")
        t_start_sync = time.monotonic()
        full_text = await provider.complete(messages=messages, max_tokens=100)
        t_sync_ms = (time.monotonic() - t_start_sync) * 1000

        print(f"  [OK] Non-streaming succeeded in {t_sync_ms:.1f} ms.")
        print(f"  Full text length: {len(full_text)} characters.")

        print("\n" + "=" * 65)
        print("  VERIFICATION RESULT: LLM Model & Endpoint PASSED!")
        print("=" * 65)

    except Exception as e:
        print(f"\n[ERROR] LLM Smoke Test FAILED: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
