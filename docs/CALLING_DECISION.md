# Inbound telephony decision

28 November 2026. **Select B, a licensed provider SIP trunk terminating at Asterisk, with AudioSocket for the local media leg.** The business supplies the purchased number. An operator with authority over the provider account maps that number to the authenticated trunk. Entering an E.164 number is a claim, not proof of control. Activation requires an independently authenticated routing event for the correct tenant, number and challenge, and a ready speech path.

| Criterion | A · Provider WebSocket | B · SIP and local Asterisk | C · Legacy Vapi |
|---|---|---|---|
| Call path and licence | Carrier owns PSTN. Vendor cloud adapts SIP to WebSocket. | Carrier owns PSTN. VoiceFlow runs call control, private media worker and assistant. | Carrier owns PSTN. VoiceFlow hands media to another processor. |
| Turn delay | Potentially one fewer local hop. Wire format, buffers and time to first audio NOT VERIFIED. | Extra local hop and codec conversion. Budget end of caller speech to first audible reply p95 ≤2.0 s. Time at VAD, STT final, LLM first output, TTS and send measured separately. | End-to-end timing and model choices depend on a third party. NOT VERIFIED. |
| Cost | Carrier minutes, connector fee, AI compute. | Carrier minutes, transfer legs, trunk/DID rental, PBX, models and operations. | Carrier, Vapi and external model charges depend on contract. |
| Fallback | Vendor must support an independently configured destination when the stream fails. | Pre-answer provider fallback and post-answer PBX transfer use different mechanisms. Independent owner mobile or voicemail avoids forwarding loops. Provider-level behaviour NOT VERIFIED. | Legacy fallback would depend on Vapi availability and explicit external authorisation. |
| Portability and private data | Cloud connector and carrier handle audio. Event/auth schemas can differ per vendor. | Carrier necessarily handles caller number and audio. Control tenant mapping and post-carrier processing locally. Standard PBX media boundary is testable without a provider. | Vapi receives live media. Legacy only, gated by telephony opt-in AND acknowledgement. |
| Effort and simulation | Shortest path with a verified vendor sandbox. Marketing page lacks an authenticated frame-level contract. | More PBX operations. Private, bounded PCM frames and isolated lifecycle events can be simulated. Full carrier interworking still requires a real trunk. | Existing SIP bridge in `backend/asterisk_ari.py:81–99`. Simulating a Vapi response does not establish self-hosted quality. |

## Operating contract

- Trust the authenticated provider trunk and the provider-assigned DID. Bind a trusted trunk/credential to the merchant during operator onboarding. Never derive trust from caller ID, a browser tenant header or a number typed into a form. A tenant with dashboard access must be unable to attest another merchant's PSTN routing. Number reservation requires expiry and reclaim review to avoid indefinite squatting.
- For B, customer audio is carried by the SIP trunk to the PBX and by a private AudioSocket connection to the call agent. VoiceFlow controls the PBX-side signalling contract; a VoiceFlow HMAC is not a purported carrier-native signature. Pre-answer health/cap routing and post-answer human transfer have separate acceptance tests. A provider is responsible for failover if the PBX is unreachable.
- Route owner traffic through the existing dashboard hostname. Scope every owner query and event to the authenticated tenant. Keep per-call media ephemeral. A recording request requires explicit retention/consent. A transcript or audio attachment is never a prerequisite to count a connected minute.
- Config target p95 ≤2.0 s is a proposed gate. Baseline p50/p95, capacity at 10/25/50, provider rent ₹____, inbound ₹____/min, transfer ₹____/min, rounding ____ and platform cost per accepted order are **NOT VERIFIED**. Assess incurred charges for forwarded calls with the owner's carrier.
- Revisit A after the provider supplies signed-event/auth details, byte framing, playback interruption, transfer and independently configured fallback. Revisit C only for an authorised legacy deployment where processor disclosure and external switches are accepted.
- Defer WhatsApp Business Calling to phase 2. Keep order-related messaging independent. Under the supplied product constraint there is no WhatsApp-to-PSTN bridge or mobile transfer. Evaluate an in-channel human endpoint before offering WhatsApp Calling. Exact prohibition wording was **NOT VERIFIED** on the two authorised Meta pages.

## Public source access log

Only the four authorised URLs below were opened for this decision. Requests contained public URLs and generic search terms. No vendor API or customer account was contacted.

1. [Exotel StreamKit](https://exotel.com/products/streamkit-cloud-connector/) describes a SIP-to-WebSocket connector. It does not establish this merchant's credentials, signing algorithm, transfer support or price.
2. [Exotel voice broadcasting](https://exotel.com/voice-broadcasting/) concerns outbound broadcasting. It does not establish inbound provisioning.
3. [WhatsApp Business Calling](https://developers.facebook.com/documentation/business-messaging/whatsapp/calling) describes the separate calling channel.
4. [WhatsApp Calling FAQ](https://developers.facebook.com/documentation/business-messaging/whatsapp/calling/faq) identifies SIP support and solution-partner media processing. Literal PSTN searches on both allowed Meta URLs returned no match.

No commercial quote, carrier certification, live activation, transfer or production SLA follows from this decision.
