# Documentation

Start with the [project README](../README.md) — setup, keys, and what works
today. These are the deeper documents.

| Document | Read it when… |
| -------- | ------------- |
| **[SETUP.md](SETUP.md)** | You're setting this up on another machine. Runtimes, venv, keys, first call, and what does not transfer across machines. |
| **[ARCHITECTURE.md](ARCHITECTURE.md)** | You're changing the code. Every folder, the data model, the request flows, and the decisions that look arbitrary but aren't. |
| **[WHATSAPP_SETUP.md](WHATSAPP_SETUP.md)** | You're connecting WhatsApp. Both routes compared, and the full Meta Cloud API setup. |
| **[PHONE-SETUP.md](PHONE-SETUP.md)** | You want a real phone number. Call forwarding, virtual numbers, what's actually free in India and what isn't. |
| **[GSM-GATEWAY.md](asterisk/GSM-GATEWAY.md)** | You're building the free route: your own SIM in an old Android, bridged to Asterisk over Bluetooth. Step by step, with checkpoints. |
| **[ASTERISK.md](asterisk/ASTERISK.md)** | You're installing Asterisk and want a softphone calling into it. The software layer only. |
| **[ASTERISK-PLAN.md](asterisk/ASTERISK-PLAN.md)** | You're deciding whether to build the realtime audio loop. Phase-by-phase effort and risk. |

| Folder | What is inside |
| ------ | -------------- |
| `media/` | Pictures and sounds for the README |
| `asterisk/` | The older plan for our own telephone exchange |
| `voice-experiments/` | OmniVoice, our own Indian voices, the voice server |
| `history/` | Old audits, reports and plans, kept as they were. File places named in them are the old ones |

Component READMEs live next to their code:
[wa-bridge](../wa-bridge/README.md).

---

## The short version

**Works now:** browser calls, real phone calls through Plivo, agents, voices and
voice cloning, bookings, stock, bills, contacts, analytics, credits with UPI
payment. The live site is [voiceguruai.in](https://voiceguruai.in).

**Pilot:** WhatsApp replies. They run on our own computer and are not open on
the live site yet.

**Costs money:** Sarvam and Plivo, by use. Groq is free within a daily limit.

The Asterisk and GSM documents describe an older plan. The live phone line does
not use them.

**Needs Linux:** Asterisk. Not Windows, not macOS — `chan_mobile` depends on
BlueZ, and WSL2 has no Bluetooth passthrough.
