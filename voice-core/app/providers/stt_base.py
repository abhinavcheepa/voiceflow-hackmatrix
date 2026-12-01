from abc import ABC, abstractmethod
from typing import List, Optional
from pydantic import BaseModel


class STTSegment(BaseModel):
    id: int
    seek: int
    start: float
    end: float
    text: str
    temperature: float
    avg_logprob: float


class STTResult(BaseModel):
    text: str
    language: str
    duration_seconds: float
    segments: List[STTSegment] = []
    provider: str = "faster-whisper"
    latency_ms: int = 0
    is_mock: bool = False



class STTProvider(ABC):
    @property
    @abstractmethod
    def name(self) -> str:
        pass

    @abstractmethod
    async def transcribe(
        self,
        audio_16k_mono_bytes: bytes,
        language: Optional[str] = None,
        prompt: Optional[str] = None
    ) -> STTResult:
        pass

