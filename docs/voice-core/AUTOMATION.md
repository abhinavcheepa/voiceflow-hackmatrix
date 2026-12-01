# voice-core Automation Rules Engine & Event Model

## 1. Event Model Specification

All domain events emitted within VoiceFlow AI and `voice-core` conform to the CloudEvents v1.0 standard in JSON format:

```json
{
  "specversion": "1.0",
  "id": "evt_call_01JAX99B123",
  "source": "/voiceflow/telephony/asterisk",
  "type": "telephony.call.ended",
  "datacontenttype": "application/json",
  "time": "2026-11-22T08:50:00Z",
  "tenantid": "a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11",
  "correlationid": "corr_01HZX87PQRS45",
  "data": {
    "call_id": "call_18991204",
    "caller_phone": "+919876543210",
    "duration_seconds": 128,
    "intent": "Booking enquiry",
    "outcome": "Booking",
    "transcript_summary": "Customer booked haircut appointment for tomorrow 4 PM.",
    "recording_s3_uri": "s3://voiceflow-assets/tenants/a0ee.../recordings/call_18991204.wav"
  }
}
```

### Standard Event Catalog

| Event Type | Producer | Description | Typical Triggers |
| :--- | :--- | :--- | :--- |
| `telephony.call.ended` | Asterisk / Backend | Call completed and audio saved. | Auto-send WhatsApp receipt/details. |
| `whatsapp.message.received`| wa-bridge / Backend | Inbound WhatsApp text or voice note arrived. | Auto-reply or human escalation. |
| `voice.clone.completed` | `voice-core` | Voice clone model trained and consent verified. | Activate agent voice in production. |
| `voice.consent.revoked` | `voice-core` | Owner revoked biometric consent. | Fall back immediately to library voice. |
| `booking.created` | Brain / Tool Engine | Appointment recorded by conversation agent. | Calendar sync & WhatsApp confirmation. |
| `bill.finalized` | Brain / Tool Engine | Digital invoice created by Jarvis assistant. | WhatsApp PDF send & SMS link. |

---

## 2. Automation Rules Engine (Trigger-Condition-Action)

The rules engine allows Indian SMB owners to automate high-touch customer workflows without manual intervention.

### 2.1 Rule Definition Structure
```json
{
  "rule_id": "rule_post_call_summary",
  "tenant_id": "a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11",
  "name": "Send WhatsApp Booking Confirmation after Call",
  "is_active": true,
  "trigger": {
    "event_type": "telephony.call.ended"
  },
  "conditions": [
    {"field": "data.outcome", "operator": "equals", "value": "Booking"},
    {"field": "data.duration_seconds", "operator": "greater_than", "value": 15},
    {"field": "data.caller_phone", "operator": "not_in_opt_outs", "value": true}
  ],
  "actions": [
    {
      "action_type": "whatsapp.send_templated_message",
      "parameters": {
        "to": "{{data.caller_phone}}",
        "template": "booking_confirmation_hi",
        "variables": {
          "business_name": "{{tenant.name}}",
          "details": "{{data.transcript_summary}}"
        }
      }
    },
    {
      "action_type": "crm.update_contact",
      "parameters": {
        "phone": "{{data.caller_phone}}",
        "status": "Customer",
        "add_note": "Booked via AI Call Agent"
      }
    }
  ]
}
```

---

## 3. Retries, Idempotency & Dead-Letter Handling

```
[Event Arrives] ──► [Idempotency Key Check in Redis]
                          │
                   (Already Seen?)
                    ├── Yes ──► [Acknowledge & Drop Duplicate]
                    └── No  ──► [Set Redis Key with TTL 24h]
                                       │
                                       ▼
                              [Evaluate Rule Conditions]
                                       │
                                  (Matches?)
                                   ├── No  ──► [Ack Event]
                                   └── Yes ──► [Execute Action Pipeline]
                                                    │
                                              (Fails?)
                                               ├── No  ──► [Audit Log & Finish]
                                               └── Yes ──► [Exponential Backoff Retry]
                                                                │
                                                         (Attempt >= 5?)
                                                           ├── No  ──► Retry after 2^n * 5s
                                                           └── Yes ──► [Route to Dead-Letter Queue]
```

### Idempotency Enforcement
1. **Idempotency Key**: Generated as `sha256(event.id + rule_id)`.
2. **Atomic Lock**: Evaluated using Redis `SET key 1 NX EX 86400`. If key exists, processing stops immediately.

### Retry Schedule & Dead-Letter Queue (DLQ)
- **Retry Policy**: Exponential jittered backoff:
  - Attempt 1: immediate
  - Attempt 2: 5s
  - Attempt 3: 20s
  - Attempt 4: 60s
  - Attempt 5: 300s
- **Dead-Letter Handling**: After 5 failed attempts, the event payload, stack trace, and execution context are moved to `automation_dlq` in PostgreSQL.
- **Alerting & Recovery**:
  - Emits Prometheus alert metric `automation_dlq_events_total`.
  - Dashboard shows "Needs Attention" badge in Settings → Automations.
  - One-click admin retry endpoint: `POST /api/automation/dlq/{event_id}/retry`.

