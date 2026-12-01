from abc import ABC, abstractmethod
from typing import Optional
from pydantic import BaseModel


class TTSConfig(BaseModel):
    voice_id: str
    text: str
    language: str = "hi"
    format: str = "ogg_opus"  # ogg_opus, wav, mp3
    sample_rate: int = 24000
    reference_audio_path: Optional[str] = None


class TTSResult(BaseModel):
    audio_bytes: bytes
    format: str
    duration_seconds: float
    provider: str
    latency_ms: int
    is_mock: bool = False



class TTSProvider(ABC):
    @property
    @abstractmethod
    def name(self) -> str:
        pass

    @abstractmethod
    async def synthesize(self, config: TTSConfig) -> TTSResult:
        pass

