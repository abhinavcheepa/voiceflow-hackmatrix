import asyncio
import os
import sys

sys.path.insert(0, os.path.abspath("backend"))
sys.stdout.reconfigure(encoding="utf-8")
import db
import brain
import whatsapp

async def main():
    print("=" * 80)
    print("        W5: LIVE TEST MESSAGE THROUGH VOICEFLOW BACKEND PIPELINE")
    print("=" * 80)
    
    sender_phone = "918815380060"
    user_text = "Namaste! Mujhe VoiceFlow AI ke baare mein jaankari chahiye."
    
    print(f"1. Inbound Test Message:")
    print(f"   From:    {sender_phone}")
    print(f"   Text:    '{user_text}'")
    print(f"   Allowlist Status: allowed={db.allowed(sender_phone)}")

    # Check conversation brief & assigned agent
    brief = db.conversation_brief(sender_phone)
    agent_id = brief.get("agent_id") or 1
    agent = db.get_agent(agent_id)
    print(f"\n2. Agent Routing & Context:")
    print(f"   Agent ID:    {agent.get('id')}")
    print(f"   Agent Name:  {agent.get('name')}")
    print(f"   Language:    {agent.get('language')}")
    print(f"   Goal:        {brief.get('goal')}")

    # Generate reply using brain pipeline
    print(f"\n3. Generating Response via Brain Engine...")
    system_p = brain.system_prompt("Abhinav", agent, brief.get("goal"))
    answer = await brain.reply(
        sender_phone,
        user_text,
        customer="Abhinav",
        kb_context="",
        prompt=system_p,
        tools_ctx={"phone": sender_phone, "name": "Abhinav", "channel": "whatsapp", "agent_id": agent.get("id")}
    )

    print(f"\n4. Backend Reply Generated:")
    print(f"   Response: '{answer}'")
    print("=" * 80)

asyncio.run(main())
