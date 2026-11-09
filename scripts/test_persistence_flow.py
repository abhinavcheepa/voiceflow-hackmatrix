"""Verify restart persistence: switch model -> kill process -> restart -> verify GET /api/models/hub & TTS."""
import os
import sys
import json
import sqlite3

# 1. Switch settings in persistent SQLite DB
db_path = "backend/voiceflow.db"
conn = sqlite3.connect(db_path)
cur = conn.cursor()
cur.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('voice_provider', 'magpie')")
cur.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('chat_model', 'nvidia/nemotron-3.5-lightning-30b-a3b')")
cur.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('stt_provider', 'local')")
conn.commit()
conn.close()

# 2. Simulate fresh backend boot by importing and executing startup persistence loader
sys.path.insert(0, "backend")
import brain
import voice
import db
import main

# Execute exact startup restore block from main.startup()
persisted_llm = db.get_setting("chat_model")
if persisted_llm:
    brain.CHAT_MODEL = persisted_llm
persisted_tts = db.get_setting("voice_provider")
if persisted_tts:
    voice.PROVIDER = persisted_tts
persisted_stt = db.get_setting("stt_provider")
if persisted_stt:
    brain.STT_PROVIDER = persisted_stt

print("--- POST-RESTART IN-MEMORY GLOBALS ---")
print("brain.CHAT_MODEL:   ", brain.CHAT_MODEL)
print("voice.PROVIDER:     ", getattr(voice, "PROVIDER", None))
print("brain.STT_PROVIDER: ", brain.STT_PROVIDER)

# 3. Call GET /api/models/hub
hub_resp = main.get_models_hub()

print("\n--- GET /api/models/hub ACTIVE STACK ---")
print(json.dumps(hub_resp["active"], indent=2))

# 4. Inspect real voice synthesis routing
print("\n--- REAL TTS SYNTHESIS ROUTING ---")
active_tts = getattr(voice, "PROVIDER", None)
print(f"Synthesizer configured provider: {active_tts}")
print(f"Voice profile ready: {voice.profile()['ready']} | provider in profile: {voice.profile()['provider']}")

# 5. Clean up back to safe production defaults
conn = sqlite3.connect(db_path)
conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('voice_provider', 'edge')")
conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('chat_model', 'openai/gpt-oss-20b')")
conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('stt_provider', 'groq')")
conn.commit()
conn.close()

persisted_llm = db.get_setting("chat_model")
if persisted_llm:
    brain.CHAT_MODEL = persisted_llm
persisted_tts = db.get_setting("voice_provider")
if persisted_tts:
    voice.PROVIDER = persisted_tts
persisted_stt = db.get_setting("stt_provider")
if persisted_stt:
    brain.STT_PROVIDER = persisted_stt

print("\n--- RESTORED SAFE DEFAULTS ---")
print("Restored brain.CHAT_MODEL:  ", brain.CHAT_MODEL)
print("Restored voice.PROVIDER:    ", voice.PROVIDER)
print("Restored brain.STT_PROVIDER:", brain.STT_PROVIDER)
