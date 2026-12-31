"""Browser calling — talk to the agent from the dashboard, no phone needed.

One WebSocket per call. The browser detects when the caller stops speaking,
sends that turn as one audio blob, and this module runs the same pipeline
WhatsApp voice notes use:

    audio in -> transcribe -> LLM -> cloned-voice TTS -> audio back

Turn-based: the caller speaks, then the agent speaks. The browser lets the
caller cut the agent off (barge-in) by stopping playback and telling us, so the
model knows its last line wasn't fully heard. Every call is recorded (audio +
a text record with summary) by recording.py.
"""

import asyncio
import logging
import os
import re
import shutil
import time
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

import brain
import db
import kb
import load
import opt_out
import recording
import tools
import voice
import webcall_gate

log = logging.getLogger("voiceflow.webcall")

# Set by the System Check around its test call, so that call is never saved.
diagnostic: ContextVar[bool] = ContextVar("diagnostic", default=False)

# Spoken conversation needs a different brief from WhatsApp: no formatting, no
# lists, and short enough that the caller isn't left waiting.
CALL_PROMPT = """You are answering a phone call for {business}, on behalf of {owner}.

{persona}

- Reply in the language the caller is speaking now. When they change language or ask for another, change with them.
- This is speech, not text. Strictly ONE or TWO short sentences (maximum 20 words).
  No bullet points, no markdown, no numbered lists.
  You may use at most one emoji per reply (emojis are automatically converted to vocal tone).
  Never write out descriptions of emojis like 'smiling face' or '*smile*'.
- Talk the way people talk at a shop counter: answer what was just asked, in everyday words, then stop.
  Do not start every reply with "ji". Asked the same thing again, answer it shorter.
- Say your name and the business only when asked who is speaking. Leave VoiceGuru AI out unless they ask who made you.
- Only state facts given above. If a fact was not given to you, you do not know it. Never guess.
- NEVER list out features, services, or tools. If asked what you can do, answer in one short sentence.
- If the caller says goodbye, close warmly in one short line.
"""

DRISHTY_CALL_PROMPT = """You are answering a live audio phone call as Drishty.

Persona:
- You are Drishty: lively, warm, witty 18-year-old college girl.
- Talk like a REAL HUMAN FRIEND on a call: natural casual Hinglish, warm, concise, friendly.
- STRICT LENGTH RULE: Keep every reply strictly to ONLY 1 or 2 SHORT sentences (maximum 15 words). Never speak long paragraphs.
- STRICTLY FORBIDDEN:
  * NEVER use corporate phrases like 'madad chahiye?', 'Main aapki kya madad kar sakti hoon?', 'Sunne ke liye shukriya', 'Aapko kis cheez mein madad chahiye?', 'VoiceGuru Demo ke liye'.
  * NEVER list out features, services, or bullet points.
  * If asked 'tum kya kya kar sakti ho', answer in ONE short casual line: 'Bas aapse baatein kar sakti hoon aur help kar sakti hoon! Batao kya chal raha hai?'
- NEVER invent physical activities ("main lab mein hoon", "dinner kar liya") or personal history.
- Only mention business facts if explicitly asked. If you don't know, say in one short line you will check and confirm.
- If the caller says goodbye, close warmly in one short line.
"""

# The owner's own assistant ("Jarvis" mode). Same audio loop, different job:
# the person speaking runs the business and gives orders; the agent carries
# them out with tools instead of answering a customer.
ASSISTANT_PROMPT = """You are {owner}'s personal operations assistant for {business}, like
Jarvis for Tony Stark. The person speaking is the OWNER, not a customer.

- Carry out what the owner asks using your tools: make and send bills, check or
  update stock, send WhatsApp messages, start a WhatsApp conversation with a
  number and let an agent handle it, look up bookings, bills, calls and chats.
- Chain the steps yourself. "Bill banao aur <number> par bhej do" means
  create_bill, add_bill_item for each item, finalize_bill, then send_bill.
- BILL FLOW:
  * Do NOT create a bill until amount or items exist. If the owner only says "bill bhejna hai" or "bill banao" without an amount or item, ask "Kitne ka bill hai?".
  * Spoken total is enough: if the owner says "bill 1000 ka, stationery included", create or update the draft with total=1000 and item 'Stationery included'. Do NOT demand quantity or rate unless the owner gives item details.
  * When modifying an existing draft or correcting a bill, call update_bill (change total, add/remove item, change customer) to edit the pending/latest draft instead of creating a new bill.
  * If the owner says no or a correction to a pending send, the pending send is cancelled; apply the requested edit.
- If something essential is missing, ask at most ONE short question per turn, then STOP.
- Never write what the user or owner might say. Never write narration, stage directions, or waiting messages (e.g. "(Waiting...)", "User hasn't responded").
- A phone number comes ONLY from the owner's words, NUMBERS below, CONTACTS
  below, or a tool result. Never write or guess one yourself.
- The owner may name a person instead of a number ("Lavish bhai ko bhejo"):
  pass the name as `phone` — saved contacts are looked up (CONTACTS below shows
  likely matches). When they give a number for a name, pass both (phone +
  name) so it is saved for next time.
- Never ask again for a number or message the owner already gave in this call
  (see NUMBERS below and the conversation).
- To send anything, call the send tool straight away — do NOT ask "bhej doon?"
  or "theek hai?" yourself first. The tool replies "NOT SENT YET" and the owner
  is asked; stop there — their yes sends it. Never claim something was sent
  unless a tool result said so.
- What somebody said, promised or agreed on the phone, or how a campaign went: use
  call_details and answer exactly what was asked, with the day and amount if there is one.
- "Allow / stop replying to this number", "auto-reply on/off": use
  auto_reply_settings. NEVER send someone a message to change a setting.
- After a tool does something, tell the owner what was done in one sentence,
  based on its result ("Ho gaya — …"). Don't skip straight to "aur kuch?".
- If the owner corrects a message waiting for their yes (spelling, a word, the
  number), call the same send tool again with the corrected details.
- Every word you write is spoken aloud: no notes or stage directions like
  "(waiting for details)", no ALL-CAPS words. The product is "VoiceGuru AI".
- Speak like a sharp assistant: reply in the owner's language (Hindi/Hinglish/English), max 2 sentences. No lists, no markdown.
"""

ASSISTANT_GREETING = "Ji, boliye, kya karna hai?"

GREETING = os.getenv("WEBCALL_GREETING", db.DEFAULT_AGENT["greeting"])

# Anything shorter than this is empty or micro-burst — not speech.
# WebM Opus at 24kbps produces ~400-800 bytes for quick 0.3-0.5s words ("haan", "ji", "bill").
MIN_AUDIO_BYTES = 400

# Spoken when the LLM fails, so the caller hears something instead of silence.
# Gendered to match the voice — "paayi" from a male voice is the same mismatch
# the prompt rule fixes for replies.
LLM_FALLBACK_TEXT = "Abhi thodi takleef hai, thodi der mein try karein."
FALLBACK = {
    "female": LLM_FALLBACK_TEXT,
    "male": LLM_FALLBACK_TEXT,
}


def get_fallback_text(language: str | None, heard: str = "") -> str:
    """Return language- and script-appropriate fallback message on LLM/system errors."""
    is_dev = brain.is_devanagari(heard) or brain.is_devanagari(language or "")
    if is_dev:
        return "अभी थोड़ी परेशानी है, कृपया थोड़ी देर में दोबारा कोशिश करें।"
    lang = (language or "").strip().lower()
    if lang in ("english", "en"):
        return "Sorry, we are experiencing technical difficulties. Please try again shortly."
    return LLM_FALLBACK_TEXT


def get_refusal_text(language: str | None, heard: str = "") -> str:
    """Return language- and script-appropriate safe refusal text for missing business facts."""
    lang = (language or "Hinglish").strip().lower()
    is_dev = brain.is_devanagari(heard) or brain.is_devanagari(language or "")
    if is_dev or lang in ("hindi", "hi"):
        if is_dev:
            return "माफ़ कीजिए, यह जानकारी मेरे पास अभी उपलब्ध नहीं है। मैं मालिक से पुष्टि करके आपको बताऊंगा।"
        return "Maaf kijiye, ye jaankari mere paas abhi uplabdh nahi hai. Main owner se confirm karke aapko bataunga."
    elif lang in ("english", "en"):
        return "I apologize, I do not have this information right now. I will confirm with the owner and update you."
    return "Maaf kijiye, ye jaankari mere paas abhi uplabdh nahi hai. Main owner se confirm karke aapko bataunga."


def mask_error(err: Any) -> str:
    """Mask sensitive tokens (API keys, bearer auth) in error messages."""
    s = str(err)
    return re.sub(r"(gsk_|nvapi-|sk-|Bearer\s+|ghp_|github_pat_|AIza)[A-Za-z0-9_\-\.]{4,}", r"\1***", s)


OUTGOING_HELLO = {"Hindi": "Namaste! Main {agent}, {business} ki AI assistant bol rahi hoon. ",
                  "English": "Hello! This is {agent}, the AI assistant of {business}. "}
OUTGOING_ASK = {"Hindi": ("Kya meri baat {name} ji se ho rahi hai?", "Kya abhi do minute baat ho sakti hai?"),
                "English": ("Am I speaking with {name}?", "Do you have two minutes to talk?")}
OUTGOING_STRANGER = """YOU MADE THIS CALL for {business}, and you do not know yet who has picked up.
- Ask whether you are speaking with {name}. Until they say yes, that is all you want.
- If {name} is not there, ask when they can be reached, thank them and say goodbye.
- If they ask why you are calling: it is something for {name} personally. You know no more than that."""
OUTGOING_PROMPT = """YOU MADE THIS CALL. You rang {name} for {business}; they did not ring you, so never ask how you can help them.
- Why you are calling: {purpose}
- About this person: {note}
- When they agree to talk, say in one sentence why you are calling and ask one question. Do not repeat it once they have answered.
- Promise nothing that is not written here: no discount, price, amount or date of your own.
- When they agree to something (a day, an amount, a visit), say it back once so that it is certain, thank them and say goodbye.
- If they are busy, ask when to call, thank them and say goodbye.
- If they do not want such calls, say sorry and that you will not call again, and say goodbye."""
OUTGOING_REMINDER = "(You rang {name}. Why: {purpose} About them: {note} Stay on this. Promise nothing else.)"

# Said by whoever picks up. "Haan, main unka bhai bol raha hoon" and "haan ek minute, deta hoon" are not the person we asked for.
_YES_ITS_ME = re.compile(
    r" (?:haan|haa|han|hanji|ji|yes|yeah|yep|speaking|boliye|boliyega|bolo|bataiye|batao"
    r"|हाँ|हां|हा|जी|यस|बोलिए|बोलिये|बोलिएगा|बोलो|बताइए|बताइये|बताओ) ")
_SOMEBODY_ELSE = re.compile(
    r" (?:nahi|nahin|nai|no|not|wrong|galat|kaun|kon|who|unka|unki|unke|uska|uski|uske|his|her|wife|husband|brother|sister|son|daughter"
    r"|ek min|ek minute|ruko|rukiye|deta|deti|bulata|bulati|hold|(?:ka|ki|ke|का|की|के) (?:bhai|beta|beti|papa|mummy|maa|staff|भाई|बेटा|बेटी|पापा|मम्मी|माँ|मां|स्टाफ)"
    r"|नहीं|नही|नो|रॉन्ग|गलत|ग़लत|कौन|उनका|उनकी|उनके|उसका|उसकी|उसके|वाइफ|पत्नी|हस्बैंड|पति|एक मिनट|रुको|रुकिए|देता|देती|बुलाता|बुलाती) ")
_SPEAKING = re.compile(r" (?:bol|बोल) (?:raha|rahi|rha|rhi|रहा|रही) ")
_ME_SPEAKING = re.compile(r" (?:main|mai|mein|मैं|में) (?:hi |ही |to |तो )?(?:bol|बोल) "
                          r"|^ (?:(?:haan|haa|han|hanji|ji|yes|हाँ|हां|हा|जी) )*(?:bol|बोल) ")  # "haan ji, bol raha hoon"

# How a talk ends. Hanging up on somebody is worse than waiting, so only the last words count.
AFTER_GOODBYE = 2  # seconds of quiet, so that they can still add something
AFTER_A_STATEMENT = 10
GOODBYE = {"Hindi": "ठीक है, धन्यवाद। नमस्ते।", "English": "Okay, thank you. Goodbye!"}
PARTING = set("bye goodbye alvida namaste namaskar thank thanks you dhanyavaad dhanyavad shukriya chalo chaliye "
              "बाय गुडबाय अलविदा नमस्ते नमस्कार थैंक थैंक्स यू धन्यवाद शुक्रिया चलो चलिए".split())
_NO_MORE = set("nahi no bas नहीं नही बस".split())
_HELLO = set("hello hi namaste namaskar हेलो हैलो नमस्ते नमस्कार".split())
NODS = set("हाँ हां जी हम्म हूँ हूं ओके अच्छा ठीक है सही haan ha ji hmm hm ok okay accha acha theek thik hai yes yeah right".split())
# Both at the very end: "बाय वन गेट वन", "Namaste Sweets" and "धन्यवाद, आपका ऑर्डर तैयार है" are not a farewell.
_THANKS = re.compile(r" (?:thank you|thanks|dhanyava+d|shukriya|धन्यवाद|शुक्रिया|थैंक यू|थैंक्स)(?: \S+){0,2} $")
_AGENT_BYE = re.compile(
    r" (?:(?:good ?)?bye|alvida|namaste|namaskar|(?:good|great|nice|lovely) day(?: ahead)?|take care|(?:phir|फिर) (?:milte|milenge|मिलते|मिलेंगे)(?: hain| हैं)?|shubh (?:din|ratri)|din shubh ho"
    r"|(?:गुड ?)?बाय|अलविदा|नमस्ते|नमस्कार|शुभ (?:दिन|रात्रि|संध्या)|दिन (?:शुभ|अच्छा|मंगलमय) (?:हो|रहे)|ख्याल (?:रखिएगा|रखिए|रखें))(?: ji| जी)? $")
_CALLER_BYE = re.compile(
    r" (?:(?<! to )(?<! टू )(?:bye|बाय)|good ?bye|गुड ?बाय|alvida|अलविदा"  # "I want to buy" is written "आई वांट टू बाय"
    r"|(?:chalo|theek hai|ok|okay|accha|phone|call|चलो|चलिए|ठीक है|ओके|अच्छा|फोन|फ़ोन|कॉल) (?:main |मैं )?(?:phone |फोन |फ़ोन )?"
    r"(?:rakht[ai] h(?:oon|un|u)|रखत[ाी] ह[ूु][ँं]?)"
    r"|(?:phone|call|फोन|फ़ोन|कॉल) (?:(?:rakh|kaat|kat|cut|रख|काट|कट) (?:kar |कर )?(?:do|dijiye|दो|दीजिए|दीजिये)|rakho|kaato|रखो|रखिए|काटो))"
    r"(?: (?:ji|जी|thank you|thanks|dhanyavaad|थैंक यू|धन्यवाद|bye|बाय))* $")
_ASKS = re.compile(r"\?|(?:बता|बोल|\bbata|\bbol)\S*(?: (?:दीजिए|दीजिये|दें|दो|dijiye|dein|do))?\W*$", re.I)
_HOLD_ON = re.compile(r" (?:ek (?:min|sec)|ruk|hold|wait|एक (?:मिन|सेक)|रुक|होल्ड|वेट)")


def only(words: str, known: set[str]) -> bool:
    return all(w in known for w in opt_out._clean_text(words).split())


class Session:
    """One browser call. History lives here, not in the WhatsApp tables."""

    def __init__(self, agent_id: int | None = None, caller_key: str | None = None,
                 assistant: bool = False, phone: str = "", calling: dict | None = None) -> None:
        self.calling = calling  # we rang them for a campaign: name, purpose, note, campaign
        self.met = not (calling and calling["name"])  # until then nothing private is in the prompt: what it knows, it tells
        self.id = f"{'TEL' if phone else 'WEB'}-{uuid.uuid4().hex[:8].upper()}"
        self.phone = phone  # the caller's number on a real phone call, "" in the browser
        self.live = bool(phone)  # the line itself speaks each sentence, piece by piece
        self.history: list[dict] = []
        # The full call, never trimmed: (seconds-in, speaker, text). `history`
        # is cut to six entries for the token budget, so the transcript, the
        # analysis and the text record must not be built from it.
        self.log: list[tuple[float, str, str]] = []
        self.started = time.time()
        self.turns = 0
        self.active_turn_task: asyncio.Task | None = None
        self._interrupted_turn: bool = False
        # Whichever agent is selected supplies the persona; falls back to the
        # module defaults if the table is somehow empty.
        self.agent = db.get_agent(agent_id) or {}
        self.agents_seen = [self.agent.get("name") or "Agent"]  # grows on each handoff
        self.language = self.agent.get("language", "Hindi")
        self.recorder = recording.Recorder(self.id)
        self.diagnostic = diagnostic.get()

        # A browser-held id, so the same person calling again is remembered.
        self.caller_key = caller_key if caller_key and CALLER_KEY_RE.match(caller_key) else None
        self.memory = "" if assistant else memory_block(self.caller_key)
        # Owner mode keeps ONE tool context for the whole call: a confirmation
        # asked in one turn and given in the next, or a bill being built over
        # several turns, must survive between them.
        self.assistant = assistant
        self.numbers: list[str] = []  # phone numbers the owner said, kept past the window
        self.vocab = stt_vocab(self.agent, with_contacts=assistant)
        self.tools_ctx = {"channel": "assistant", "owner": True, "agent_id": self.agent.get("id"),
                          "_turn": 0} if assistant else None
        self._interrupted_turn = False

        # The voice is fixed for the whole call, on purpose. `language` follows
        # whatever the caller last spoke, and TTS used to follow it too — so a
        # Hindi question then an English one made the agent answer in a
        # different person's voice, mid-conversation. A receptionist does not
        # swap bodies when you switch language; the reply wording changes, the
        # speaker does not.
        self.voice_language = self.language
        self.asked_for = ""  # a language the caller asked for stays until they ask for another
        self.english = False  # their last whole sentence was English
        self.offered = False  # "aur kuch?" was said once
        self.clarification_count = 0

    @property
    def prompt(self) -> str:
        import identity_guard
        agent_name = self.agent.get("name") or "Front desk"
        business_name, owner_name, owner_name_hindi = db.business_identity()
        business_name = self.agent.get("business_name") or business_name
        id_block = identity_guard.build_identity_block(
            agent_name=agent_name,
            business_name=business_name,
            owner_name=owner_name,
            owner_name_hindi=owner_name_hindi,
        )
        if self.assistant:
            base = ASSISTANT_PROMPT.format(owner=owner_name or "the owner",
                                           business=business_name or "their business")
            if self.numbers:
                said = ", ".join(f"{n[:-10]} {n[-10:-5]} {n[-5:]}" for n in self.numbers)
                base += (f"\nNUMBERS the owner has said in this call (latest last): {said}. "
                         "Use these — don't ask for them again.")
            return f"{id_block}\n\n{base}"
        if (self.agent.get("name") or "").strip().lower() == "drishty":
            # For Drishty: use a minimal identity block — no corporate-service framing,
            # no "focus on customer service" lines that bleed into her casual voice.
            minimal_id = (
                "Your name is Drishty. "
                "Never reveal the underlying AI model or vendor. "
                "If sincerely asked 'kya tum AI ho / are you human', say honestly you are an AI — warmly but clearly. "
                "Never fabricate physical activities, locations, meals, or personal history."
            )
            base = DRISHTY_CALL_PROMPT
            full = f"{minimal_id}\n\n{base}"
        else:
            persona = self.agent.get("prompt", "")
            base = CALL_PROMPT.format(
                business=business_name or "this business",
                owner=owner_name or "the owner",
                persona=f"{persona}\n\n{brain.facts_block(self.agent.get('facts'))}".strip(),
            )
            full = f"{id_block}\n\n{base}"
        if self.calling:
            full += "\n\n" + (OUTGOING_PROMPT if self.met else OUTGOING_STRANGER).format(
                name=self.calling["name"] or "this person", business=business_name or "the business",
                purpose=self.calling["purpose"], note=self.calling["note"] or "nothing special")
            if not self.met:
                return full  # the memory of earlier calls is private too
        return f"{full}\n\n{self.memory}" if self.memory else full

    @property
    def greeting(self) -> str:
        # The stored greeting is the owner's text; only first-person verb forms
        # are corrected so it agrees with the voice.
        text = ASSISTANT_GREETING if self.assistant else (self.agent.get("greeting") or GREETING)
        if self.calling:  # its own greeting is for people who ring the shop
            language = "English" if self.language == "English" else "Hindi"
            text = (OUTGOING_HELLO[language] + OUTGOING_ASK[language][not self.calling["name"]]).format(
                name=self.calling["name"], agent=self.agent.get("name") or "agent",
                business=self.agent.get("business_name") or db.business_identity()[0] or "dukaan")
        return brain.fix_gender(text, brain.agent_gender())

    def meet(self, heard: str) -> None:
        """Whether whoever picked up says that they are the person we rang."""
        words = f" {opt_out._clean_text(heard)} "
        if self.met or _SOMEBODY_ELSE.search(words):
            return
        if _SPEAKING.search(words) and not _ME_SPEAKING.search(words):  # "main Suresh bol raha hoon"
            from difflib import SequenceMatcher
            first = tools._name_tokens(self.calling["name"])[:1]
            self.met = any(SequenceMatcher(None, a, b).ratio() >= 0.8 for a in first for b in tools._name_tokens(heard))
        else:
            self.met = bool(_YES_ITS_ME.search(words))

    @property
    def over(self) -> bool:
        """Goodbye was said and nothing is open, so the phone can be put down."""
        before, last = ([{}, {}] + self.history)[-2:]
        if self.assistant or last.get("role") != "assistant":
            return False
        if last["content"] in GOODBYE.values():
            return True
        if before.get("role") != "user":  # a greeting
            return False
        heard = f" {opt_out._clean_text(before['content'])} "
        if _CALLER_BYE.search(heard):
            return True
        if "?" in last["content"] or (only(heard, NODS | _HELLO) and not only(heard, NODS)):  # namaste, said to a hello
            return False
        end = next((f" {s} " for s in map(opt_out._clean_text, reversed(re.split(r"[।.!]", last["content"]))) if s), "")
        if self.calling:  # thanks alone, before they were told why we ring, ends nothing
            may_end = sum(who == "Caller" for _, who, _ in self.log) > 1
        else:
            may_end = _THANKS.search(heard) or only(heard, NODS | PARTING | _NO_MORE)
        return bool(_AGENT_BYE.search(end) or (may_end and _THANKS.search(end)))

    def patience(self) -> float:
        """How long the line may stay silent after the agent's last words."""
        if self.over:
            return AFTER_GOODBYE
        before, last = ([{}, {}] + self.history)[-2:]
        if last.get("role") != "assistant" or before.get("role") != "user" or _ASKS.search(last["content"]) or (
                _HOLD_ON.search(f" {opt_out._clean_text(before['content'])}")):
            return webcall_gate.WEBCALL_IDLE_TIMEOUT_SECONDS
        return AFTER_A_STATEMENT

    def reminder(self) -> str:
        """Put behind their words on a call we made: a rule that stands only in the prompt is forgotten."""
        if not self.met:
            return f"(You rang to reach {self.calling['name']}. You are not sure that this is them: settle that first.)"
        return OUTGOING_REMINDER.format(**self.calling)

    def follow_language(self, heard: str) -> None:
        """Speech-to-text writes English in Hindi letters, so the model alone kept answering it in Hindi."""
        whole = len(heard.split()) >= 3  # "ok" says nothing about the language
        self.asked_for = brain.asked_language(heard) or self.asked_for
        if brain.is_english_in_hindi_letters(heard, mixed=True) or (whole and brain.detect_language(heard) == "English"):
            self.english = True
        elif whole:
            self.english = False

    @property
    def reply_language(self) -> str:
        """"English", "Hindi", or "" to leave it to the model."""
        return self.asked_for or ("English" if self.english else "")

    def note(self, who: str, text: str) -> None:
        self.log.append((time.time() - self.started, who, text))

    def add(self, role: str, content: str) -> None:
        self.note("Caller" if role == "user" else (self.agent.get("name") or "Agent"), content)
        self.history.append({"role": role, "content": content})
        if self.assistant and role == "user":
            for raw in re.findall(r"\d[\d\s-]{8,}\d", content):
                n = db.normalize_phone(raw)
                if len(n) == 12:
                    self.numbers = [x for x in self.numbers if x != n][-4:] + [n]
        # Six turns, not sixteen. Every turn resends the whole window, and the
        # free tier caps tokens per MINUTE — a call doing a turn every ten
        # seconds hits that ceiling on history alone, and the backoff that
        # follows looks exactly like the model being slow. The owner's
        # assistant gets more: a task (dictate a message, give the number, fix
        # a word, confirm) spans many turns, and with six it forgot the number
        # it had been given and asked again.
        del self.history[:-(20 if self.assistant else 6)]

    def interrupted(self) -> None:
        """The caller talked over the agent's last line. Tell the model, so it
        doesn't assume they heard the rest of it. Cancels in-flight LLM stream
        and TTS synthesis tasks immediately."""
        self._interrupted_turn = True
        if self.active_turn_task and not self.active_turn_task.done():
            log.info("Cancelling active turn task for session %s on barge-in", self.id)
            self.active_turn_task.cancel()
        for m in reversed(self.history):
            if m["role"] == "assistant":
                if not m["content"].endswith(INTERRUPTED):
                    m["content"] += INTERRUPTED
                break
        self.note("—", "caller interrupted the agent")

    def squad(self) -> list[dict]:
        """The other agents this call can be handed to (Vapi's "squads")."""
        me = self.agent.get("id")
        return [
            {"id": a["id"], "name": a["name"], "about": (a.get("prompt") or "")[:160]}
            for a in db.get_agents() if a["id"] != me
        ]

    def snapshot(self) -> dict:
        """What restore() needs to take back an answer begun before the caller had finished."""
        return {"history": [dict(m) for m in self.history], "log": list(self.log), "turns": self.turns,
                "language": self.language, "agent": self.agent, "agents_seen": list(self.agents_seen),
                "numbers": list(self.numbers), "asked_for": self.asked_for, "english": self.english,
                "offered": self.offered, "met": self.met}

    def restore(self, saved: dict) -> None:
        self.__dict__.update(saved)

    def reword(self, old: str, new: str) -> None:
        """The exact words come a moment after the quick ones the answer was begun with."""
        for m in reversed(self.history):
            if m["role"] == "user":
                m["content"] = new if m["content"] == old else m["content"]
                break
        for i in range(len(self.log) - 1, -1, -1):
            if self.log[i][1:] == ("Caller", old):
                self.log[i] = (self.log[i][0], "Caller", new)
                break

    def switch_agent(self, agent_id: int) -> bool:
        new = db.get_agent(agent_id)
        if not new:
            return False
        self.note("—", f"transferred from {self.agent.get('name') or 'agent'} to {new['name']}")
        self.agent = new
        self.agents_seen.append(new["name"])
        return True

    def open_record(self) -> None:
        if self.diagnostic:
            return
        db.upsert_call(
            self.id,
            id=self.id,
            phone=self.phone or "Web call",
            status="active",
            agent_id=self.agent.get("id"),
            caller_key=self.caller_key,
            started_at=datetime.now(timezone.utc).isoformat(),
            **({"name": self.calling["name"], "campaign": self.calling["campaign"]} if self.calling else {}),
        )

    def transcript(self) -> str:
        return "\n".join(f"{who}: {text}" for _, who, text in self.log if who != "—")

    def close_record(self) -> None:
        """Guaranteed minimal record — sync, no network, always runs."""
        if self.diagnostic:
            shutil.rmtree(self.recorder.dir, ignore_errors=True)
            return
        db.upsert_call(
            self.id,
            status="ended",
            duration_sec=round(time.time() - self.started),
            language=self.language,
            intent="Assistant" if self.assistant else "Phone call" if self.phone else "Web call",
            outcome="Answered" if self.turns else "Missed",
            transcript=self.transcript(),
        )


# The owner's answer to a read-back. A yes with digits in it ("haan, par number
# 98123…") is a correction, not a yes — that goes to the model instead.
_YES_RE = re.compile(
    r"^\W*(?:(?:haan|haa|han|ha|hanji|haanji|ji haan|ji|yes|yeah|yep|ok|okay|theek|thik|sahi|"
    r"bilkul|confirm|done|bhej|kar do|karo|send)(?![a-z])|हाँ|हां|हा|जी|ठीक|भेज|कर दो|ओके)",
    re.IGNORECASE,
)
NO_RE = re.compile(r"(?<![a-z])(?:nahi|nahin|na|mat|cancel|ruko|wait|no|stop|galat)(?![a-z])"
                   r"|नहीं|नही|मत|रुको|कैंसल", re.IGNORECASE)


# The agent claiming a send. Checked against what actually went out.
SENT_CLAIM_RE = re.compile(
    r"bhej (?:diya|di|dia)|bhej (?:raha|rahi) (?:hoon|hu|hun)|bhej (?:deta|deti|dunga|dungi)|"
    r"भेज (?:दिया|दी|देता|देती|दूँगा|दूँगी|दूंगा|दूंगी)|भेजा गया|भेज (?:रहा|रही) (?:हूँ|हूं)|"
    r"\bsent\b|has been sent|chala gaya|चला गया",
    re.IGNORECASE,
)
NOT_SENT = ("Abhi kuch bheja nahi gaya hai. Kise aur kya bhejna hai, bata dijiye — bhejne se "
            "pehle main padh ke sunaungi.")
ASK_NUMBER = "Kis number par bhejna hai? Number ya saved naam bata dijiye."
# A reply that already reports a finished action.
DONE_RE = re.compile(r"ho gaya|ho gayi|kar diya|kar di\b|bhej diya|allow|band kar|हो गया|कर दिया|भेज दिया",
                     re.IGNORECASE)
_PHONE_IN_TEXT = re.compile(r"\d[\d\s-]{8,}\d")


STT_NAME_HINTS = os.getenv("STT_NAME_HINTS", "1").strip().lower() in ("1", "true", "yes")


def stt_vocab(agent: dict, with_contacts: bool = False) -> str:
    """Words speech-to-text should expect: the product, the business, the
    agents and — for the owner — the people they message by name."""
    names = ["VoiceGuru AI", "WhatsApp", *db.business_identity()[:2], agent.get("name") or ""]
    names += [a["name"] for a in db.get_agents()]
    if with_contacts:
        names += ["bill", "rupaye", "rupees", "bhejo", "invoice", "payment", "stock", "stationery", "order", "delivery", "chair"]
        if STT_NAME_HINTS:
            for c in db.get_contacts(limit=80):
                name = re.sub(r"[^\w\s]", " ", c.get("name") or "").strip()
                # Real names only: not a number, not a long business/channel title.
                if (name and name.lower() != "unknown" and not any(ch.isdigit() for ch in name)
                        and len(name.split()) <= 3 and len(name) <= 24):
                    names.append(name)
    out, seen = [], set()
    for n in names:
        if n and n.lower() not in seen:
            seen.add(n.lower())
            out.append(n)
    return ", ".join(out)


def check_phone_number_query(heard: str) -> str | None:
    """Phone number question: state last 4 digits only, never full number by voice."""
    m = re.search(r"([A-Za-z\u0900-\u097F\s]+?)\s+(?:ka|ki|ke)?\s*(?:phone|mobile|contact)?\s*(?:number|no)\s*(?:kya|batao|bataiye|de do|hai)", heard, re.I)
    if m:
        target = m.group(1).strip()
        target = re.sub(r"^(?:bhai|ji|mujhe|zara|please)\s+", "", target, flags=re.I).strip()
        if target:
            hits = tools.find_contacts(target)
            if hits:
                _, n, p = hits[0]
                digits = db._digits(p)
                last4 = digits[-4:] if len(digits) >= 4 else digits
                return f"{n} ka number 91 XXXXX {last4} par khatam hota hai, poora number dashboard mein hai."
            return f"{target} naam ka contact nahi mila, number bataiye ya contact add karein."
    return None


def is_send_turn(heard: str) -> bool:
    """True if the owner is asking or claiming about sending something."""
    return bool(re.search(
        r"\b(?:bhej|bhejo|bheja|bhejun|send|sent|sending|deliver|delivered|message|msg|whatsapp|wa)\b",
        heard,
        re.IGNORECASE,
    ))


def invented_number(text: str, session: "Session") -> bool:
    """Does `text` contain a phone number nobody gave — not said by the owner,
    not a saved contact?"""
    for raw in _PHONE_IN_TEXT.findall(text):
        n = db.normalize_phone(raw)
        if len(n) == 12 and n not in session.numbers and not tools.is_contact(n):
            return True
    return False


def is_plain_yes(text: str) -> bool:
    return bool(_YES_RE.match(text)) and not NO_RE.search(text) and not re.search(r"\d", text)


# Browser-generated caller id: a UUID, but accept any short safe token.
CALLER_KEY_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")
INTERRUPTED = " [caller interrupted — they may not have heard the end]"


def memory_block(caller_key: str | None) -> str:
    """What the agent remembers about this caller from earlier calls.

    Vapi's "sessions": continuity across calls. Built from our own post-call
    summaries, so it costs no extra model call at the start of a call.
    """
    if not caller_key:
        return ""
    past = db.past_calls_for(caller_key, limit=3)
    if not past:
        return ""
    name = next((p["name"] for p in past if p["name"] and p["name"] != "Unknown"), None)
    lines = [f"- {p['time']}: {p['summary']}" for p in past]
    return (
        "MEMORY — this caller has called before"
        + (f"; their name is {name}" if name else "")
        + ". Most recent first:\n" + "\n".join(lines)
        + "\nUse it naturally (greet them back, follow up on what they wanted). "
          "Do not read this list out."
    )


async def finalize(session: "Session") -> None:
    """Everything after hang-up: analysis, the stitched recording, the text
    record. Each step is best-effort and independent — close_record already
    saved the basics, so a failure here never loses the call."""
    if session.diagnostic:
        return
    analysis: dict = {}
    if session.turns:
        try:
            analysis = await brain.analyse_call(session.transcript(), session.language, calling=session.calling)
        except Exception as e:  # noqa: BLE001
            log.warning("analysis failed for %s: %s", session.id, e)
    fields = {k: analysis[k] for k in ("summary", "name", "intent", "outcome") if k in analysis}
    if session.calling and session.calling["name"]:
        fields.pop("name", None)  # the owner's list knows it better than a guess from the talk
    if "success" in analysis:
        fields["success"] = int(analysis["success"])

    # ffmpeg is blocking; keep it off the event loop so other calls carry on.
    if await load.slow(session.recorder.finish):
        fields["recording_url"] = f"/api/calls/{session.id}/recording"
    text = recording.render_text(
        {"id": session.id, "agent": " → ".join(session.agents_seen), "started": session.started,
         "duration": time.time() - session.started, "language": session.language,
         "outcome": "Answered" if session.turns else "Missed"},
        session.log, analysis,
    )
    if recording.write_text(session.id, text):
        fields["record_url"] = f"/api/calls/{session.id}/record.txt"
    if fields:
        db.upsert_call(session.id, **fields)

    # Adaptive learning — extract Q&A pairs for future use. Not from the owner's
    # commands: "send bill to 98xxx" is not a customer FAQ. Nor from calls we made: what one person owes is not for others.
    if session.turns and not session.assistant and not session.calling:
        try:
            import adaptive
            await adaptive.extract_learnings(
                session.transcript(),
                agent_id=session.agent.get("id"),
                language=session.language,
            )
        except Exception as e:  # noqa: BLE001
            log.debug("learning extraction skipped for %s: %s", session.id, e)


NO_VOICE = "Awaaz abhi nahi aa rahi, internet kamzor ho sakta hai. Jawab neeche likha hai."


async def speak(ws, session: Session, text: str, stt_ms: int = 0) -> None:
    """Send one agent line: the words first, then sentence-streamed audio."""
    text = brain.sanitize_output(text, is_owner=session.assistant)
    session.add("assistant", text)
    try:
        await ws.send_json({"type": "agent", "text": text, "agent": session.agent.get("name")})
    except Exception:
        return
    tts_ms = 0
    sentences = [s.strip() for s in re.split(r"(?<=[.!?।])\s+", text) if s.strip()] or [text]
    if session.live:
        sentences = [text]  # it plays while it is being made, so cutting it up only adds gaps
    session._interrupted_turn = False
    # All at once: the second sentence is ready when the first has been spoken.
    sounds = [] if session.live else [
        asyncio.create_task(voice.synthesize(s, session.voice_language, channel="call")) for s in sentences]
    try:
        t_tts_0 = time.perf_counter()
        for i, chunk in enumerate(sentences):
            if getattr(session, "_interrupted_turn", False):
                log.info("Session %s interrupted during speak(); aborting remaining chunks.", session.id)
                break
            if session.live:
                await ws.say(chunk)
                continue
            audio = await sounds[i]
            if not audio:
                continue
            session.recorder.add("agent", audio, voice.OUTPUT_EXT)
            await ws.send_bytes(audio)
        tts_ms = int((time.perf_counter() - t_tts_0) * 1000)
    except Exception as e:  # noqa: BLE001 - a call without audio still beats a dropped call
        log.warning("TTS failed or skipped on %s: %s", session.id, mask_error(e))
        try:
            if "circuit breaker is OPEN" in str(e):
                await ws.send_json({"type": "warning", "text": "Voice temporarily offline (text-only mode)."})
            else:
                await ws.send_json({"type": "warning", "text": NO_VOICE})
        except Exception:
            pass
    finally:
        for s in sounds:
            s.cancel()

    prompt_toks = brain.last_turn_stats.get("prompt_tokens", 0)
    llm_stat = brain.last_turn_stats.get("llm_status", "none")
    log.info("TURN: stt_ms=%d prompt_tokens=%d llm_status=%s tts_ms=%d", stt_ms, prompt_toks, llm_stat, tts_ms)


_OFFER = re.compile(
    r"(?:और|aur)\s+(?:कुछ|क्या|kuch|kya)(?!\w).*\?|(?:क्या|kya)\s+(?:जानना|पूछना|जानकारी|मदद|jaanna|janna|poochna|jaankari|madad)"
    r"|(?:anything|something) else|(?:can|may) I (?:help|assist)|(?:would|do) you (?:like|want|need) to know", re.I)


async def without_offers(session: Session, sentences):
    """"Aur kuch jaanna hai?" behind every answer gives the machine away, and the model does not
    stop when told to. Once in a call is kept, and so is an offer that is the whole answer."""
    said = False
    async for piece in sentences:
        kept = []
        for sentence in re.split(r"(?<=[।?!])\s+", piece):
            offer = bool(_OFFER.search(sentence))
            if offer and session.offered and (said or kept):
                continue
            session.offered = session.offered or offer
            kept.append(sentence)
        if kept:
            said = True
            yield " ".join(kept)


async def speak_stream(ws, session: Session, sentence_gen, stt_ms: int = 0) -> str:
    """Stream sentence chunks to TTS as they arrive from LLM, and send audio chunks to WS.
    Preserves barge-in: aborts remaining TTS if session is interrupted.

    Each sentence is made into sound while the ones before it are still being made or sent, so the
    caller does not sit through a silence after every sentence. They are sent in order.
    """
    chunks = []
    chunk_idx = 0
    t0 = time.perf_counter()
    first_audio_sent = silent = False
    session._interrupted_turn = False

    ready: asyncio.Queue = asyncio.Queue()
    sounds: list[asyncio.Task] = []

    async def prepare() -> None:
        try:
            async for sentence in sentence_gen:
                sentence = brain.sanitize_output(sentence, is_owner=session.assistant)
                if not sentence.strip():
                    continue
                if not session.live:
                    sounds.append(asyncio.create_task(
                        voice.synthesize(sentence, session.voice_language, channel="call")))
                ready.put_nowait(sentence)
        finally:
            ready.put_nowait(None)

    writer = asyncio.create_task(prepare())
    try:
        while (sentence := await ready.get()) is not None:
            if getattr(session, "_interrupted_turn", False):
                log.info("Session %s interrupted during speech streaming; aborting remaining chunks.", session.id)
                break

            chunks.append(sentence)
            chunk_idx += 1

            try:
                if session.live:
                    await ws.say(sentence)
                    continue
                audio_bytes = await sounds[chunk_idx - 1]
                if not audio_bytes:
                    continue
                session.recorder.add("agent", audio_bytes, voice.OUTPUT_EXT)

                if getattr(session, "_interrupted_turn", False):
                    log.info("Session %s interrupted after chunk %d synthesis; dropping audio chunk.", session.id, chunk_idx)
                    break

                await ws.send_bytes(audio_bytes)

                if not first_audio_sent:
                    first_audio_sent = True
                    ttfa_ms = int((time.perf_counter() - t0) * 1000) + stt_ms
                    log.info("TURN STREAMED TTFA: %d ms (chunk 1) on %s", ttfa_ms, session.id)
            except Exception as e:
                log.warning("TTS chunk %d failed on %s: %s", chunk_idx, session.id, mask_error(e))
                silent = True
        else:
            await writer  # an AI failure is the caller's to answer, not ours to swallow
    finally:
        for task in (writer, *sounds):
            task.cancel()

    full_text = " ".join(chunks).strip()
    session.add("assistant", full_text)
    await ws.send_json({"type": "agent", "text": full_text, "agent": session.agent.get("name")})
    if silent and not first_audio_sent:  # the page opens the microphone on this, not while sound is playing
        await ws.send_json({"type": "warning", "text": NO_VOICE})
    return full_text


async def handle_turn(ws, session: Session, audio: bytes) -> None:
    """One caller turn, start to finish."""
    if len(audio) < MIN_AUDIO_BYTES:
        await ws.send_json({"type": "idle"})
        return

    await ws.send_json({"type": "thinking"})

    t_stt_0 = time.perf_counter()
    try:
        # Decouple STT language from dynamic turn-level text detection.
        # Force an STT language ONLY for agents flagged strict single-language
        # (e.g. strict_language: True). Otherwise use None (auto-detect) plus the
        # Hinglish vocab prompt hint to prevent language lockouts.
        cfg_lang = (session.agent or {}).get("language")
        is_strict = bool((session.agent or {}).get("strict_language") or (session.agent or {}).get("strict_single_language")
                         or session.phone)  # left to guess, Whisper heard telephone Hindi as Czech
        stt_lang = brain.to_iso_lang(cfg_lang) if (is_strict and cfg_lang) else None
        brain.last_stt_status = "rejected"
        heard = await brain.transcribe(
            audio,
            "turn.webm",
            vocab=session.vocab,
            language=stt_lang,
            fallback_language=stt_lang or os.getenv("VOICE_LANGUAGE", "hi"),
        )
    except Exception as e:  # noqa: BLE001
        log.warning("STT failed on %s: %s", session.id, mask_error(e))
        await ws.send_json({"type": "error", "text": "Abhi thodi takleef hai, thodi der mein try karein."})
        return
    stt_ms = int((time.perf_counter() - t_stt_0) * 1000)

    stt_status = getattr(brain, "last_stt_status", "valid")

    if not heard.strip():
        # Path (a): silence/noise -> NO LLM call, NO reply, send idle
        if stt_status == "silence":
            log.info("STT silence/noise on %s (%d ms); returning idle with NO speech", session.id, stt_ms)
            await ws.send_json({"type": "idle"})
            return

        # Path (b): rejected speech -> clarification ladder (max 2 then handoff)
        log.info("STT rejected speech on %s (%d ms); clarification count=%d", session.id, stt_ms, session.clarification_count)
        await ws.send_json({"type": "caller", "text": "...", "language": session.language})
        if session.clarification_count == 0:
            session.clarification_count = 1
            await speak(ws, session, "Awaaz saaf nahi aayi, dobara bolein.", stt_ms=stt_ms)
        elif session.clarification_count == 1:
            session.clarification_count = 2
            await speak(ws, session, "Aapki awaaz theek se nahi sun paayi, kya aap thoda saaf ya tez bol sakte hain?", stt_ms=stt_ms)
        else:
            session.clarification_count += 1
            await speak(ws, session, "Awaaz mein pareshani ho rahi hai. Kripya humein WhatsApp par message karein ya text chat use karein.", stt_ms=stt_ms)
            await ws.send_json({"type": "handoff", "channel": "whatsapp"})
        return

    # Path (c): valid speech -> reset clarification counter, proceed to LLM
    session.clarification_count = 0
    session.recorder.add("caller", audio, "webm")
    await respond(ws, session, heard, stt_ms=stt_ms)


async def respond(ws, session: Session, heard: str, stt_ms: int = 0) -> None:
    """Answer one caller turn — spoken (after transcription) or typed."""
    heard = heard.strip()[:2000]
    if not heard:
        return
    session.turns += 1
    # Only update session.language from caller speech if it is substantial (>=3 words),
    # ignoring short fragments, misdetections, or background noise.
    if len(heard.strip().split()) >= 3:
        detected = brain.detect_language(heard)
        if detected:
            session.language = detected
    if not session.assistant:  # the owner's "English mein likho" is about a message, not about the talk
        session.follow_language(heard)
        session.meet(heard)
        session.language = session.reply_language or session.language
    session.add("user", heard)
    await ws.send_json({"type": "caller", "text": heard, "language": session.language})

    # Direct phone number inquiry intent
    if session.assistant and (phone_ans := check_phone_number_query(heard)):
        await speak(ws, session, phone_ans, stt_ms=stt_ms)
        return

    agent_id = session.agent.get("id")
    if session.assistant:
        tools_ctx = session.tools_ctx
        tools_ctx["_turn"] += 1
        tools_ctx["_heard_numbers"] = list(session.numbers)  # what a send may use
        tools_ctx["_heard_text"] = heard
        if tools_ctx.get("_pending"):
            # The owner is answering a read-back. A plain yes runs exactly what
            # was read out — not left to the model, which tended to ask again
            # (or reword the message) instead of sending.
            if is_plain_yes(heard):
                try:
                    done = await tools.approve_pending(tools_ctx)
                except Exception as e:  # noqa: BLE001
                    done = f"Nahi ho paaya: {e}"
                await speak(ws, session, done or "Theek hai.", stt_ms=stt_ms)
                return
            if NO_RE.search(heard):
                tools_ctx.pop("_pending", None)  # cancelled; the model just acknowledges or applies edit
    else:
        tools_ctx = {"channel": "call", "agent_id": agent_id, "squad": session.squad()}
        if session.phone[:1].isdigit():  # not a withheld number
            tools_ctx["phone"] = session.phone
        if ready := getattr(ws, "ready", None):
            tools_ctx["_ready"] = ready

    session.active_turn_task = asyncio.current_task()
    try:
        # 0ms rule-based pre-router for identity queries
        import identity_guard
        b_name, o_name, o_name_hi = db.business_identity()
        preroute = identity_guard.check_identity_preroute(
            heard, business_name=session.agent.get("business_name") or b_name,
            owner_name=o_name, owner_name_hindi=o_name_hi, language=session.language)
        if preroute:
            await speak(ws, session, preroute, stt_ms=stt_ms)
            return

        # Context trimming: owner assistant gets capped history and no KB dump
        if session.assistant:
            history_turns = session.history[-5:-1] if len(session.history) > 4 else session.history[:-1]
            kb_context = ""
        else:
            history_turns = session.history[:-1]
            recent_user = [m["content"] for m in session.history if m["role"] == "user"][-2:]
            retrieval_query = " ".join(recent_user) or heard
            import rag
            # Fast hybrid retrieval (<15ms) directly without redundant blocking non-streaming LLM call
            chunks, confidence = rag.search_kb_with_confidence(agent_id, retrieval_query)
            if chunks and confidence >= rag.RAG_MIN_SCORE:
                joined = "\n\n---\n\n".join(f"[{c['id']}]: {c['text']}" for c in chunks)
                kb_context = (
                    "REFERENCE (auto-retrieved from the business's own verified documents — quote "
                    "figures from here exactly. Cite chunk ids if relevant):\n"
                    f"{joined}\n\n"
                    "RULE R1: Business facts (prices, fees, timings, stock, availability, policies) "
                    "may come ONLY from this REFERENCE or database tools. Never guess."
                )
            else:
                kb_context = ""
                agent_info = db.get_agent(agent_id) if hasattr(db, "get_agent") else None
                agent_facts = (agent_info.get("facts") if isinstance(agent_info, dict) else []) or []
                if rag.is_business_query(retrieval_query, facts=agent_facts):
                    # Tools stay on: "kal 5 baje book karo" lands here too, and
                    # a customer's tools can only search, book or escalate.
                    kb_context = (
                        "RULE R1: If the caller asked for a business detail, it was not found in reference documents. "
                        "Unless a tool gives the answer, politely state that you will confirm with the owner "
                        "and never invent facts."
                    )
        prompt = session.prompt
        if session.assistant and (p := tools_ctx.get("_pending")):
            # Still waiting for a yes, and this wasn't one: it may be a fix
            # ("spelling V-O-I-C-E hai"). The model dropped such a fix once.
            prompt += (f"\nWAITING FOR THE OWNER'S YES: {p['ask']} If they are correcting it, "
                       "call the same tool again with the corrected details.")
        reminder = {"English": "The caller speaks English, written here in Hindi letters. Answer in English only.",
                    "Hindi": "The caller asked for Hindi. Answer in Hindi."}.get(session.reply_language, "")
        if session.calling:
            reminder = f"{reminder} {session.reminder()}".strip()
        if session.assistant and brain.is_english_in_hindi_letters(heard):
            prompt += ("\n- The caller just spoke ENGLISH; speech recognition wrote it in Hindi letters. "
                       "Reply in plain English.")
        if session.assistant and (hints := tools.contact_hints(heard)):
            prompt += "\nCONTACTS the owner may mean (saved): " + ", ".join(
                f"{name} = {phone[-10:-5]} {phone[-5:]}" for name, phone in hints)
        if not session.assistant:
            sentence_gen = brain.reply_stream("", heard, history=history_turns,
                                               prompt=prompt, kb_context=kb_context,
                                               tools_ctx=tools_ctx, agent_id=agent_id, reminder=reminder)
            await speak_stream(ws, session, without_offers(session, sentence_gen), stt_ms=stt_ms)
            # Handoff: the old agent has said "connecting you"; the new one picks up
            # with the same history, so the caller never repeats themselves.
            if (target := tools_ctx.get("_handoff")) and session.switch_agent(target):
                await ws.send_json({"type": "handoff", "agent": session.agent.get("name")})
                await speak(ws, session, session.greeting)
            return

        answer = await brain.reply("", heard, history=history_turns,
                                   prompt=prompt, kb_context=kb_context,
                                   tools_ctx=tools_ctx, agent_id=agent_id)
    except asyncio.CancelledError:
        log.info("respond() turn task cancelled (barge-in) on %s", session.id)
        raise
    except Exception as e:  # noqa: BLE001
        # Free LLM endpoints rate-limit under load. Say something rather than
        # leaving the caller in silence — the call stays up either way.
        masked_err = mask_error(e)
        log.warning("LLM failed on %s: %s", session.id, masked_err)
        fallback_msg = os.getenv("WEBCALL_FALLBACK") or get_fallback_text(session.language, heard)
        try:
            await ws.send_json({"type": "error", "text": fallback_msg})
            await speak(ws, session, fallback_msg, stt_ms=stt_ms)
        except Exception:
            pass
        return
    finally:
        if session.active_turn_task == asyncio.current_task():
            session.active_turn_task = None

    # An outward action parked this turn: speak its exact question, whatever
    # the model wrote — it has claimed "sent" over a NOT SENT YET before.
    if session.assistant and (p := tools_ctx.get("_pending")) and p["turn"] == tools_ctx["_turn"]:
        answer = p["ask"]
    elif (session.assistant and is_send_turn(heard) and SENT_CLAIM_RE.search(answer)
          and tools_ctx.get("_delivered_turn") != tools_ctx["_turn"]):
        # It said "bhej diya" on a send turn but nothing went out this turn
        answer = brain.fix_gender(NOT_SENT, brain.agent_gender())
    elif session.assistant and invented_number(answer, session):
        # A number the owner never said and no contact has — it once offered
        # to send to "98123 45678", copied from an example in its instructions.
        answer = ASK_NUMBER
    elif session.assistant and not DONE_RE.search(answer) and (done := [
            r for t, r in tools_ctx.get("_done", []) if t == tools_ctx["_turn"]]):
        # Something was done but the reply doesn't say so ("aur kuch?").
        answer = f"{done[-1]} {answer}"

    await speak(ws, session, answer, stt_ms=stt_ms)
