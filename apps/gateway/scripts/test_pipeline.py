import base64
import os
import sys
from pathlib import Path

from sarvamai import SarvamAI

# ---------------------------------------------------------
# UTF-8 Console Configuration for Windows
# ---------------------------------------------------------
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")
if sys.stderr.encoding and sys.stderr.encoding.lower() != "utf-8":
    sys.stderr.reconfigure(encoding="utf-8")

def load_env(env_path=".env"):
    """Load environment variables from .env file without external dependencies."""
    paths_to_check = [
        Path(env_path),
        Path(__file__).resolve().parents[3] / ".env",
        Path.cwd() / ".env"
    ]
    for path in paths_to_check:
        if path.is_file():
            with open(path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        key, val = line.split("=", 1)
                        os.environ.setdefault(key.strip(), val.strip().strip("\"'"))
            break

def main():
    load_env()
    api_key = os.getenv("SARVAM_API_KEY")
    if not api_key:
        raise ValueError("SARVAM_API_KEY not found in environment or .env file.")

    client = SarvamAI(api_subscription_key=api_key)

    print("=" * 65)
    print("  Sarvam AI Telugu Voice Pipeline Test")
    print("  (Text-to-Speech -> Speech-to-Text -> Conversational LLM)")
    print("=" * 65)

    # ---------------------------------------------------------
    # 1. Text-to-Speech (TTS) Test
    # ---------------------------------------------------------
    print("\n[1/3] Testing Text-to-Speech (TTS) [bulbul:v3]...")
    greeting_text = "నమస్కారం! మా కస్టమర్ సపోర్ట్ సర్వీస్‌కి స్వాగతం. మీకు ఎలా సహాయం చేయగలను?"
    print(f"  Input text: \"{greeting_text}\"")

    tts_response = client.text_to_speech.convert(
        text=greeting_text,
        language_code="te-IN",
        speaker="kavitha",
        model="bulbul:v3",
        output_audio_codec="wav"
    )

    sample_audio_file = "telugu_sample.wav"
    if tts_response.audios:
        audio_data = base64.b64decode(tts_response.audios[0])
        with open(sample_audio_file, "wb") as f:
            f.write(audio_data)
        print("  [OK] Audio synthesized successfully!")
        print(f"  [OK] Saved to: {sample_audio_file} ({len(audio_data)} bytes)")
    else:
        print("  [ERROR] No audio data received.")
        return

    # ---------------------------------------------------------
    # 2. Speech-to-Text (STT) Test
    # ---------------------------------------------------------
    print("\n[2/3] Testing Speech-to-Text (STT) [saaras:v3]...")
    print(f"  Feeding audio file: {sample_audio_file}")

    with open(sample_audio_file, "rb") as audio_stream:
        stt_response = client.speech_to_text.transcribe(
            file=audio_stream,
            language_code="te-IN",
            model="saaras:v3"
        )

    transcribed_text = stt_response.transcript
    print(f"  [OK] Transcribed Text: \"{transcribed_text}\"")
    print(f"  [OK] Detected Language: {stt_response.language_code}")

    # ---------------------------------------------------------
    # 3. Chat / Conversational LLM Test
    # ---------------------------------------------------------
    print("\n[3/3] Testing Conversational LLM [sarvam-105b-conversations]...")
    customer_query = "నా బ్యాంక్ ఖాతాలో బ్యాలెన్స్ ఎలా చెక్ చేయాలో చెప్పండి."
    print(f"  Customer Query: \"{customer_query}\"")

    chat_response = client.chat.completions(
        model="sarvam-105b-conversations",
        messages=[
            {
                "role": "system",
                "content": "మీరు ఒక ప్రొఫెషనల్ B2B వాయిస్ కాలింగ్ AI అసిస్టెంట్. సమాధానం స్పష్టంగా, మర్యాదగా మరియు 2-3 వాక్యాలలో ఇవ్వండి."
            },
            {
                "role": "user",
                "content": customer_query
            }
        ],
        temperature=0.3,
        max_tokens=250
    )

    llm_reply = chat_response.choices[0].message.content
    print(f"  [OK] Agent Response:\n{llm_reply}")

    # ---------------------------------------------------------
    # Complete Calling Loop: Synthesize LLM Response
    # ---------------------------------------------------------
    print("\n[Pipeline Closing] Converting Agent Reply to Speech...")
    reply_tts = client.text_to_speech.convert(
        text=llm_reply,
        language_code="te-IN",
        speaker="kavitha",
        model="bulbul:v3",
        output_audio_codec="wav"
    )

    reply_audio_file = "telugu_agent_reply.wav"
    if reply_tts.audios:
        reply_audio_data = base64.b64decode(reply_tts.audios[0])
        with open(reply_audio_file, "wb") as f:
            f.write(reply_audio_data)
        print(f"  [OK] Saved final voice response to: {reply_audio_file} ({len(reply_audio_data)} bytes)")

    print("\n" + "=" * 65)
    print("  Success! All 3 Sarvam AI APIs are fully working in Telugu.")
    print("=" * 65)

if __name__ == "__main__":
    main()
