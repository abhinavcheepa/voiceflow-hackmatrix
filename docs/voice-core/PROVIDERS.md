# voice-core Provider Adapters & Selection Policy

## 1. Provider Adapter Interfaces

All providers implement strict asynchronous Python abstract base classes (ABCs) in `voice-core`. This guarantees zero vendor lock-in and uniform metrics emission.

### 1.1 `STTProvider`
```python
from abc import ABC, abstractmethod
from typing import AsyncIterator, Optional, List
from pydantic import BaseModel

class STTWord(BaseModel):
    word: str
    start: float
    end: float
    probability: float

class STTResult(BaseModel):
    text: str
    language: str
    language_probability: float
    duration_seconds: float
    latency_ms: int
    words: Optional[List[STTWord]] = None

class STTProvider(ABC):
    @property
    @abstractmethod
    def name(self) -> str: ...

    @abstractmethod
    async def transcribe(
        self,
        audio_bytes: bytes,
        language: str = "auto",
        prompt: Optional[str] = None
    ) -> STTResult:
        """Transcribe discrete audio buffer."""
        ...

    @abstractmethod
    async def transcribe_stream(
        self,
        audio_stream: AsyncIterator[bytes],
        language: str = "auto"
    ) -> AsyncIterator[str]:
        """Streaming transcription for live conversational turns."""
        ...
```

### 1.2 `TTSProvider`
```python
from abc import ABC, abstractmethod
from typing import AsyncIterator, Optional
from pydantic import BaseModel

class TTSConfig(BaseModel):
    voice_id: str
    language: str = "hi"
    speed: float = 1.0
    pitch: float = 0.0
    sample_rate: int = 24000
    format: str = "ogg_opus" # ogg_opus, mp3, wav
    watermark: bool = True

class TTSProvider(ABC):
    @property
    @abstractmethod
    def name(self) -> str: ...

    @abstractmethod
    async def synthesize(
        self,
        text: str,
        config: TTSConfig,
        embedding_bytes: Optional[bytes] = None
    ) -> bytes:
        """Synthesize text into full audio buffer."""
        ...

    @abstractmethod
    async def synthesize_stream(
        self,
        text: str,
        config: TTSConfig,
        embedding_bytes: Optional[bytes] = None
    ) -> AsyncIterator[bytes]:
        """Chunked audio streaming for phone calls (< 400ms time-to-first-byte)."""
        ...
```

### 1.3 `CloneProvider`
```python
from abc import ABC, abstractmethod
from typing import Optional
from pydantic import BaseModel

class CloneResult(BaseModel):
    voice_id: str
    embedding_bytes: bytes
    speaker_gender: str
    sample_rate: int
    duration_processed: float

class CloneProvider(ABC):
    @property
    @abstractmethod
    def name(self) -> str: ...

    @abstractmethod
    async def extract_embedding(
        self,
        clean_audio_wav: bytes,
        target_language: str = "hi-IN"
    ) -> CloneResult:
        """Extract voice signature vector from clean audio sample."""
        ...
```

---

## 2. Provider Candidate Matrix & License Review Status

| Provider / Model | Pipeline Role | Hosting Strategy | License Status | Commercial Status | Review Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **faster-whisper** (CTranslate2) | Primary STT | Self-Hosted GPU Worker | **MIT** | Approved for Commercial SaaS | Runs on local NVIDIA L4/T4 GPU. Zero egress cost, full data privacy on premise. |
| **Sarvam AI (Saaras STT)** | Secondary STT (Indic Fallback) | Managed Indian Cloud API | **Commercial SaaS Terms** | Approved (Subject to API billing) | Exceptional accuracy on Marathi, Tamil, Telugu dialects and code-switching. Data residency commitment NOT VERIFIED. |
| **Chatterbox Multilingual** | Primary TTS & Cloning | Self-Hosted GPU Worker | **Pending Review (Model card states MIT)** | **UNKNOWN UNTIL REVIEWED** | Verify weights license: Ensure non-commercial clauses do not exist on the underlying backbone (e.g. Llama-based speech). |
| **Sarvam AI (Bulbul TTS)** | Secondary TTS & Instant Clone | Managed Indian Cloud API | **Commercial Terms (Beta)** | Approved for SaaS Beta | Natural Indian prosody, Hindi/Hinglish accent fidelity. |
| **ElevenLabs** | Emergency Fallback TTS | Managed US Cloud API | **Commercial Enterprise** | Approved for Commercial SaaS | Highest quality fallback; higher latency (~800ms) and USD billing. |
| **Microsoft Edge TTS (legacy)** | Dev/Test TTS only | Direct Client Extraction | **Unlicensed / Reverse-Engineered** | **STRICTLY PROHIBITED IN PRODUCTION** | Edge TTS uses undocumented internal endpoints with no commercial license. Removed from production path. |
| **OpenVoice v2 (legacy)** | Legacy Clone | Self-Hosted Local | **Creative Commons BY-NC 4.0** | **NON-COMMERCIAL (PROHIBITED)** | CC-BY-NC forbids commercial SaaS. Must be completely decommissioned prior to public launch. |

---

## 3. Fallback & Circuit Breaker Policy

```
[STT Inbound Request]
       │
       ▼
[Primary: faster-whisper GPU] ──(Fails or Latency > 1200ms 3x)──► [Trip Circuit]
       │                                                                │
  (Healthy)                                                         (Fallback)
       │                                                                ▼
       ▼                                                   [Secondary: Sarvam Saaras STT]
[Return Transcript]                                                     │
                                                                   (Healthy)
                                                                        ▼
                                                               [Return Transcript]
```

```
[TTS Synthesis Request]
       │
       ▼
[Target is Cloned Voice?]
  ├── Yes ──► [Primary: Chatterbox GPU] ──(Error)──► [Secondary: Sarvam Instant Clone]
  │                                                               │
  │                                                            (Error)
  │                                                               │
  │                                                               ▼
  │                                                  [Tertiary: ElevenLabs PVC Clone]
  │
  └── No (Standard Voice)
             │
             ▼
        [Primary: Chatterbox Multilingual] ──(Error)──► [Secondary: Sarvam Bulbul] ──(Error)──► [Tertiary: ElevenLabs]
```

### Circuit Breaker Configuration Parameters
- **Failure Threshold**: 3 consecutive errors or timeouts within a 20-second rolling window.
- **Trip Duration**: 45 seconds in `OPEN` state before allowing a canary probe (`HALF_OPEN`).
- **Timeout Ceilings**:
  - Synchronous STT: **800ms** hard timeout before tripping to secondary provider.
  - Streaming TTS TTFB: **500ms** hard timeout before tripping.

---

## 4. Latency & Financial Cost Budgets

| Operation | Target p50 Latency | Target p95 Latency | Primary Provider | Fallback Provider | Estimated Cost per Turn |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **WhatsApp Voice STT** | 250ms | 450ms | faster-whisper (local) | Sarvam Saaras API | ₹0.00 (Self-hosted) / ₹0.04 (Fallback) |
| **WhatsApp Reply TTS** | 350ms | 600ms | Chatterbox (local) | Sarvam Bulbul API | ₹0.00 (Self-hosted) / ₹0.06 (Fallback) |
| **Phone Call Stream STT** | 180ms | 300ms | faster-whisper (local) | Sarvam Saaras API | ₹0.00 (Self-hosted) / ₹0.05/min |
| **Phone Call Stream TTS** | 220ms (TTFB) | 400ms (TTFB) | Chatterbox (local) | Sarvam Bulbul API | ₹0.00 (Self-hosted) / ₹0.08/min |
| **Voice Clone Extraction** | 8.5s | 25.0s | Chatterbox GPU | Sarvam Clone Beta | ₹0.00 (Self-hosted) / ₹2.50 per profile |

