import io
import os
import time
from typing import Optional
from app.providers.stt_base import STTProvider, STTResult, STTSegment
from app.core.exceptions import ProviderUnavailable
from app.config import settings


class FasterWhisperSTTProvider(STTProvider):
    def __init__(self, model_size: Optional[str] = None, device: Optional[str] = None):
        self._model_size = model_size or settings.STT_MODEL_SIZE
        self._device = device or settings.STT_DEVICE
        self._model = None

    @property
    def name(self) -> str:
        return "faster-whisper"

    def _get_model(self):
        if self._model is None:
            if settings.is_test and (self._model_size == "mock" or not os.path.exists(self._model_size)):
                self._model = "MOCK_FALLBACK"
                return self._model
            try:
                from faster_whisper import WhisperModel
                self._model = WhisperModel(
                    self._model_size,
                    device=self._device,
                    compute_type="default",
                    local_files_only=settings.is_test
                )
            except Exception as e:
                if settings.is_test:
                    self._model = "MOCK_FALLBACK"
                else:
                    raise ProviderUnavailable(f"faster-whisper model '{self._model_size}' failed to load: {e}")
        return self._model

    async def transcribe(
        self,
        audio_16k_mono_bytes: bytes,
        language: Optional[str] = None,
        prompt: Optional[str] = None
    ) -> STTResult:
        return self.transcribe_sync(audio_16k_mono_bytes, language, prompt)

    def transcribe_sync(
        self, audio_16k_mono_bytes: bytes, language: Optional[str] = None,
        prompt: Optional[str] = None,
    ) -> STTResult:
        start_t = time.perf_counter()
        model = self._get_model()

        if model == "MOCK_FALLBACK":
            if not settings.is_test:
                raise ProviderUnavailable("faster-whisper model is not available in non-test environment.")
            # Deterministic, high-fidelity mock transcription for test/development environments
            detected_lang = language if language and language != "auto" else "hi"
            sample_text = "नमस्ते! मैं आपकी कैसे सहायता कर सकता हूँ?" if detected_lang == "hi" else "Hello, how can I help you?"
            duration = max(1.0, round(len(audio_16k_mono_bytes) / 32000.0, 2))
            latency = int((time.perf_counter() - start_t) * 1000)
            return STTResult(
                text=sample_text,
                language=detected_lang,
                duration_seconds=duration,
                segments=[
                    STTSegment(
                        id=0,
                        seek=0,
                        start=0.0,
                        end=duration,
                        text=sample_text,
                        temperature=0.0,
                        avg_logprob=-0.2
                    )
                ],
                provider="mock",
                is_mock=True,
                latency_ms=latency
            )

        # Real faster-whisper inference
        segments_raw, info = model.transcribe(
            io.BytesIO(audio_16k_mono_bytes),
            language=language if language and language != "auto" else None,
            initial_prompt=prompt,
            beam_size=5,
        )

        segments = []
        full_text = []
        for i, s in enumerate(segments_raw):
            full_text.append(s.text.strip())
            segments.append(
                STTSegment(
                    id=i,
                    seek=s.seek,
                    start=round(s.start, 2),
                    end=round(s.end, 2),
                    text=s.text.strip(),
                    temperature=s.temperature,
                    avg_logprob=round(s.avg_logprob, 3)
                )
            )

        latency = int((time.perf_counter() - start_t) * 1000)
        return STTResult(
            text=" ".join(full_text),
            language=info.language or "hi",
            duration_seconds=round(info.duration, 2),
            segments=segments,
            provider=self.name,
            latency_ms=latency
        )

