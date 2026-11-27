# VoiceFlow inbound calling audit

28 November 2026. Baseline `a7c19cc44436b6a2a0f8a06600d8dd4fb9a38168`, branch `wa-stability`. **Exists** means source was located. Runtime behaviour in this baseline review is **NOT VERIFIED**.

| Layer | Status | Evidence and engineering consequence |
|---|---|---|
| Owner dashboard | Partial | `src/main.jsx:28–45`, `src/AppShell.jsx:44–46,61–65`. Calls, browser calls, WhatsApp, agents and voice studio have routes. The route array has no purchased-number onboarding, tenant plan, approval queue or per-number ROI page. |
| Existing backend | Partial | `backend/main.py:535–569,586–605,1167–1214,1575,1843`, `backend/db.py:33,85,90`. Call log, outbound/Vapi, agent editing and settings use the existing backend. New number claims and orders need a tenant database and independently verifiable ownership. |
| Provider control | Needs-change | `backend/vapi.py:166–195`, `backend/asterisk_ari.py:81–99,104–137,146–158`, `asterisk/extensions.conf:47–55`. Existing inbound dialplan answers before routing. ARI has an optional Vapi leg and otherwise releases the call after the greeting and delay. Raw ARI event dispatch awaits each handler. No self-hosted PSTN media conversation or proved human transfer in this path. |
| Speech and orchestration | Partial | `backend/brain.py:519,561,692,1390,1578`, `backend/voice.py:564,633`, `backend/webcall.py:277,527,592`. Browser conversation and interruption are reusable ideas. No carrier-stream session in these entry points. |
| Privacy and tenant identity | Partial | `backend/outbound_http.py:34–74`, `backend/vapi.py:170`, `backend/voice_core_client.py:9`, `voice-core/app/core/auth.py:14–74`, `voice-core/app/config.py:42–48,180–182`. Core keys derive tenant from stored hashes. Master backend token and a caller-supplied tenant ID cannot substitute for that identity. Backend and core implement different outbound controls. Offline assurance across all transports is NOT VERIFIED. |
| Voice services | Partial | `voice-core/app/api/v1/stt.py:24–36,82`, `tts.py:34,148`, `voices.py:25,155,183` (same directory), `voice-core/app/main.py:97,160`. File transcription, synthesis, voice lifecycle and DB health exist. Streaming STT, carrier TTS playback timing and true turn latency are missing from the inspected entry points. |
| Transactions and orders | Partial | `backend/tools.py:193–218,321–351,363–371`, `backend/db.py:2216–2222`. Booking, billing and callback recording exist. Channel-level draft lookup is unsuitable for concurrent multi-tenant callers. Owner approval must be transactional and specific to a tenant and draft. |
| WhatsApp and post-call work | Partial | `backend/main.py:618,651`, `backend/whatsapp.py:146,243,426`, `wa-bridge/package.json:15`, `backend/automation.py:48–68,98–108`, `voice-core/app/workers/arq_worker.py:36–47`. Existing messaging and inline rules are distinct from a durable post-call worker. Worker registers a clone job. Delivery and owner identity for approvals need independent proof. |
| Storage and migrations | Partial | `voice-core/app/storage/models.py:14–101`, `voice-core/alembic/env.py:20`, `voice-core/alembic/versions/0005_tenants_table.py:12–13`. Alembic and tenants exist. The model inventory has no purchased numbers, signed verification events, call legs, usage meter or approval drafts. |
| Production deployment | Needs-change | `docker-compose.yml:2,35,63,72–73`, `voice-core/docker-compose.yml:2,35,65,79,96,115–155`, `voice-core/Dockerfile:20–24`, `compose.voicestudio.yml:8`, `backend/main.py:90`, `backend/studio.py:30,177`. Separate stacks, fixed container names, production Caddy host binds and separate test services. Ensure synthetic env and isolated volumes. An available studio route does not prove production isolation. |
| Tests | Partial | `backend/test_w3c_proofs.py:27,69,78,99`, `voice-core/tests/test_voice_core.py:1118,1254,1267,1530`, `wa-bridge/chat_history.test.js:17`. Existing test definitions cover pieces. This audit did not execute them. Human transcript accuracy, provider transfer, latency, concurrent capacity, pricing and carrier routing are NOT VERIFIED. |

## Baseline command output

`git status --short --branch`

```text
## wa-stability
```

`git worktree list --porcelain`

```text
worktree C:/Users/PC/Desktop/all hacathon project/voiceflow-hackmatrix
HEAD a7c19cc44436b6a2a0f8a06600d8dd4fb9a38168
branch refs/heads/wa-stability
```

Selected raw `git grep -n -E` output at this baseline:

```text
asterisk/extensions.conf:54: same => n,Stasis(${AI_APP},inbound)
backend/asterisk_ari.py:125:    if VAPI_SIP_URI:
backend/asterisk_ari.py:126:        await bridge_to_vapi(channel_id)
backend/asterisk_ari.py:130:        await asyncio.sleep(6)
backend/automation.py:68:    await evaluate_rules_for_event(event_id, event_type, payload)
backend/automation.py:120:            await whatsapp.send_text(to, text)
backend/brain.py:519:def get_degraded_llm_reply(phone: str, message: str) -> str:
backend/brain.py:561:async def _post(client: httpx.AsyncClient, url: str, **kwargs) -> httpx.Response:
backend/db.py:33:CREATE TABLE IF NOT EXISTS calls (
backend/db.py:85:CREATE TABLE IF NOT EXISTS settings (
backend/db.py:90:CREATE TABLE IF NOT EXISTS agents (
backend/main.py:90:app.include_router(studio.router)
backend/main.py:586:@app.post("/api/calls/outbound")
backend/main.py:910:        result = await whatsapp.send_text(to, text)
backend/main.py:1194:@app.post("/api/agents/with-documents")
backend/main.py:1575:@app.websocket("/api/web-call/ws")
backend/main.py:1843:@app.post("/api/vapi/webhook")
backend/outbound_http.py:34:def check_outbound_url_policy(url: str, purpose: str = "general") -> None:
backend/test_w3c_proofs.py:27:async def test_text_only_degraded_mode_when_tts_unavailable():
backend/vapi.py:162:        config["server"] = {"url": f"{PUBLIC_URL}/api/vapi/webhook", "secret": WEBHOOK_SECRET}
backend/vapi.py:170:async def _post(path: str, payload: dict) -> dict:
backend/voice.py:564:async def synthesize(text: str, language: str | None = None,
docker-compose.yml:72:      - ./Caddyfile:/etc/caddy/Caddyfile:ro
docker-compose.yml:73:      - ./dist:/srv/voiceflow:ro
src/main.jsx:31:          <Route path="calls" element={<Calls />} />
src/main.jsx:32:          <Route path="web-call" element={<WebCall />} />
src/main.jsx:33:          <Route path="whatsapp" element={<WhatsApp />} />
src/main.jsx:35:          <Route path="agents" element={<Agents />} />
src/main.jsx:40:          <Route path="voice-studio" element={<VoiceStudio />} />
voice-core/app/api/v1/stt.py:36:        audio_bytes = await file.read()
voice-core/app/core/auth.py:14:async def verify_api_key(
voice-core/app/core/auth.py:67:def get_current_tenant_id(request: Request) -> str:
voice-core/app/storage/models.py:93:class Tenant(Base):
voice-core/app/storage/models.py:101:class TenantApiKey(Base):
voice-core/app/workers/arq_worker.py:44:    functions = [process_voice_clone_job]
voice-core/tests/test_voice_core.py:1267:async def test_two_tenant_isolation_and_cross_tenant_rejection():
wa-bridge/package.json:15:    "whatsapp-web.js": "1.34.7"
```

## Where to add what

| Layer | Planned file or integration point |
|---|---|
| Persistence and identity | Calling models under `voice-core/app/storage/`, versioned Alembic migration, hashed-key dependency and server-derived tenant scope. |
| Owner API and provider ingress | Calling router under `voice-core/app/api/`, production reverse proxy under `/api/numbers`, tenant-authenticated owner events and an independently authenticated telephony ingress. |
| Real-time media | Dedicated `call-agent/` service, adapter, streaming voice-core interfaces, bounded audio sessions and explicit failure outcomes. |
| Order desk | Tenant-scoped catalogue, party history, read-back and approval workflow, arq jobs with durable actions and replay. |
| Dashboard | `src/pages/Calling.jsx`, `src/main.jsx`, `src/AppShell.jsx`, links from Calls and Agents. |
| Delivery and QA | Production Compose and test image, synthetic-only fixtures, migration/adapter/API/UI/latency tests, actual diffs and a separate live-carrier test script. |

Provider account ownership, media protocol details specific to a purchased plan, SIM routing, failover charges, consent policy, trained model availability and achievable service levels remain NOT VERIFIED.
