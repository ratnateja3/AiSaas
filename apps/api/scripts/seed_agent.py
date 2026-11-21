import argparse
import asyncio
import os
import sys
import uuid
from pathlib import Path

# Add repo root to pythonpath
repo_root = Path(__file__).resolve().parents[3]
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))
shared_dir = repo_root / "packages" / "shared"
if str(shared_dir) not in sys.path:
    sys.path.insert(0, str(shared_dir))

from sqlalchemy import select
from shared.database import get_async_session_factory
from shared.models.identity import Organization, Plan, User
from shared.models.agents import Agent, AgentVersion


async def seed_agent(language: str = "te-IN", speaker: str = "kavitha") -> tuple[uuid.UUID, uuid.UUID]:
    """Seeds default plan, organization, user, and agent (default Telugu)."""
    session_factory = get_async_session_factory()
    async with session_factory() as session:
        # 1. Ensure Plan exists
        stmt = select(Plan).where(Plan.name == "Standard")
        res = await session.execute(stmt)
        plan = res.scalar_one_or_none()
        if not plan:
            plan = Plan(
                name="Standard",
                monthly_price_paise=100000,
                included_minutes=100,
                per_minute_paise=150,
                max_concurrent_calls=5,
            )
            session.add(plan)
            await session.flush()

        # 2. Ensure Organization exists
        stmt = select(Organization).where(Organization.slug == "acme-corp")
        res = await session.execute(stmt)
        org = res.scalar_one_or_none()
        if not org:
            org = Organization(
                name="Acme Corp",
                slug="acme-corp",
                country="IN",
                timezone="Asia/Kolkata",
                plan_id=plan.id,
                status="active",
            )
            session.add(org)
            await session.flush()

        # 3. Ensure User exists
        stmt = select(User).where(User.email == "admin@acme.com")
        res = await session.execute(stmt)
        user = res.scalar_one_or_none()
        if not user:
            user = User(
                email="admin@acme.com",
                full_name="Admin User",
                password_hash="argon2id_placeholder",
                is_active=True,
            )
            session.add(user)
            await session.flush()

        # 4. Check if Telugu Agent exists
        agent_name = "Telugu Support Agent" if language == "te-IN" else f"{language} Support Agent"
        stmt = select(Agent).where(Agent.org_id == org.id, Agent.name == agent_name)
        res = await session.execute(stmt)
        agent = res.scalar_one_or_none()

        first_messages = {
            "te-IN": "నమస్కారం! నేను మీకు ఎలా సహాయపడగలను?",
            "hi-IN": "नमस्ते! मैं आपकी क्या सहायता कर सकता हूँ?",
            "ta-IN": "வணக்கம்! நான் உங்களுக்கு எவ்வாறு உதவ முடியும்?",
            "en-IN": "Hello! How can I assist you today?",
        }
        first_msg = first_messages.get(language, "నమస్కారం! నేను మీకు ఎలా సహాయపడగలను?")

        if not agent:
            agent = Agent(
                org_id=org.id,
                name=agent_name,
                description=f"Automated voice assistant in {language}",
                direction="both",
                status="active",
            )
            session.add(agent)
            await session.flush()

            version = AgentVersion(
                agent_id=agent.id,
                version=1,
                system_prompt=(
                    f"You are a professional, helpful customer service AI voice assistant. "
                    f"Respond naturally, concisely, and politely in 1-2 sentences in {language}."
                ),
                first_message=first_msg,
                primary_language=language,
                secondary_languages=[],
                stt_config={"model": "saaras:v3-realtime", "endpointing": "vad"},
                llm_config={"model": "sarvam-105b-conversations", "temperature": 0.3},
                tts_config={"model": "bulbul:v3", "speaker": speaker, "sample_rate": 8000},
                vad_config={"snr_threshold": 1.8, "min_speech_rms": 75.0, "silence_timeout_ms": 600},
                max_call_seconds=180,  # Cap at 3 minutes for test calls
                silence_timeout_seconds=15,
                created_by=user.id,
            )
            session.add(version)
            await session.flush()

            agent.active_version_id = version.id
            await session.commit()
            print(f"Created Agent '{agent.name}' (ID: {agent.id}, Version: {version.id}) in Organization '{org.name}' ({org.id})")
        else:
            print(f"Agent '{agent.name}' already exists (ID: {agent.id}, Active Version: {agent.active_version_id})")

        return org.id, agent.id


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Seed voice agent")
    parser.add_argument("--lang", default="te-IN", help="Primary language (default: te-IN)")
    parser.add_argument("--speaker", default="kavitha", help="TTS speaker persona (default: kavitha)")
    args = parser.parse_args()

    asyncio.run(seed_agent(language=args.lang, speaker=args.speaker))
