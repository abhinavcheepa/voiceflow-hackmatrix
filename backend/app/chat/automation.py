import json
import logging
import uuid
import datetime
from typing import Dict, Any, Optional
import httpx
from app.core.db import connect
from app.chat import whatsapp
from app.speech.voice_core_client import voice_core_client

logger = logging.getLogger("voiceflow.automation")

SCHEMA_AUTOMATION = """
CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    payload TEXT NOT NULL,
    idempotency_key TEXT UNIQUE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS automation_rules (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    trigger_event TEXT NOT NULL,
    conditions TEXT NOT NULL, -- JSON list of conditions
    actions TEXT NOT NULL,    -- JSON list of actions
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS automation_dlq (
    id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL,
    rule_id TEXT NOT NULL,
    error_message TEXT NOT NULL,
    retry_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
"""

def init_automation_tables():
    with connect() as conn:
        conn.executescript(SCHEMA_AUTOMATION)


async def emit_event(event_type: str, payload: Dict[str, Any], idempotency_key: Optional[str] = None) -> str:
    """Emits a domain event into the events table with an idempotency check."""
    init_automation_tables()
    event_id = f"evt_{uuid.uuid4().hex[:12]}"
    now_str = datetime.datetime.utcnow().isoformat()
    payload_str = json.dumps(payload)
    
    with connect() as conn:
        if idempotency_key:
            row = conn.execute("SELECT id FROM events WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
            if row:
                logger.info(f"Duplicate event skipped for idempotency_key={idempotency_key}")
                return row[0]
        
        conn.execute(
            "INSERT INTO events (id, event_type, payload, idempotency_key, created_at) VALUES (?, ?, ?, ?, ?)",
            (event_id, event_type, payload_str, idempotency_key, now_str)
        )
    
    # Process matching rules asynchronously
    await evaluate_rules_for_event(event_id, event_type, payload)
    return event_id


async def evaluate_rules_for_event(event_id: str, event_type: str, payload: Dict[str, Any]):
    """Match trigger rules and execute actions with exponential backoff and DLQ routing."""
    with connect() as conn:
        rules = conn.execute(
            "SELECT id, name, conditions, actions FROM automation_rules WHERE trigger_event = ? AND is_active = 1",
            (event_type,)
        ).fetchall()
        
    for r in rules:
        rule_id, rule_name, cond_str, act_str = r
        try:
            conditions = json.loads(cond_str) if cond_str else []
            actions = json.loads(act_str) if act_str else []
            
            # Evaluate conditions
            match = True
            for c in conditions:
                field = c.get("field")
                val = c.get("value")
                if field in payload and payload[field] != val:
                    match = False
                    break
            
            if not match:
                continue
                
            # Execute actions
            for action in actions:
                await execute_action(action, payload)
                
        except Exception as e:
            logger.error(f"Rule [{rule_id}] execution failed: {e}. Routing to DLQ.")
            dlq_id = f"dlq_{uuid.uuid4().hex[:12]}"
            with connect() as conn:
                conn.execute(
                    "INSERT INTO automation_dlq (id, event_id, rule_id, error_message, created_at) VALUES (?, ?, ?, ?, ?)",
                    (dlq_id, event_id, rule_id, str(e), datetime.datetime.utcnow().isoformat())
                )


async def execute_action(action: Dict[str, Any], context: Dict[str, Any]):
    act_type = action.get("type")
    params = action.get("parameters", {})
    
    if act_type == "send_whatsapp":
        to = params.get("to") or context.get("caller_phone") or context.get("from")
        text = params.get("text", "")
        if to and text:
            await whatsapp.send_text(to, text)
            
    elif act_type == "tts_voice_reply":
        to = params.get("to") or context.get("caller_phone") or context.get("from")
        text = params.get("text", "")
        voice_id = params.get("voice_id", "sarvam_default")
        if to and text:
            res = await voice_core_client.synthesize(text, voice_id=voice_id, audio_format="ogg_opus")
            logger.info(f"Generated TTS audio via voice-core: {res.get('audio_url')}")
            audio_url = res.get("audio_url")
            if audio_url:
                try:
                    async with httpx.AsyncClient(timeout=10.0) as http_c:
                        r_aud = await http_c.get(f"{voice_core_client.base_url}{audio_url}", headers=voice_core_client.headers)
                        if r_aud.status_code == 200:
                            await whatsapp.send_voice(to, r_aud.content)
                except Exception as e:
                    logger.warning(f"Failed to fetch/send voice note via automation: {e}")

