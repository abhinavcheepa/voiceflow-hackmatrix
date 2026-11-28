"""Local, consented OmniVoice previews. The customer speech router never loads this engine."""
import io
import json
import logging
from pathlib import Path
import threading
import unicodedata
import wave

from fastapi import HTTPException

from app.api.v1.stt import stt_provider
from app.config import settings
from app.core.audio import convert_to_wav_16k_mono


PHRASES = {
    "hi": "यह मेरी आवाज़ है और इस परीक्षण के लिए मेरी अनुमति है",
    "en": "This is my voice and I agree to use it for this preview",
}
# Shipped as data so the workspace can list languages before loading the optional model.
PREVIEW_LANGUAGES = json.loads(Path(__file__).with_name("omnivoice_languages.json").read_text(encoding="utf-8"))
log = logging.getLogger(__name__)
_lock = threading.Lock()
_model = None


def _words(text):
    normalized = unicodedata.normalize("NFD", text.casefold())
    return " ".join("".join(" " if unicodedata.category(c).startswith("P") else c
                            for c in normalized).split())


def _engine():
    global _model
    if _model is None:
        import torch
        from omnivoice import OmniVoice
        device = settings.OMNIVOICE_DEVICE
        _model = OmniVoice.from_pretrained(
            settings.OMNIVOICE_MODEL, device_map=device,
            dtype=torch.float32 if device == "cpu" else torch.float16,
        )
    return _model


def enroll(raw: bytes, language: str, sample_path: Path, prompt_path: Path):
    try:
        wav = convert_to_wav_16k_mono(raw, max_seconds=12.1)
        with wave.open(io.BytesIO(wav)) as reader:
            if (reader.getframerate(), reader.getnchannels(), reader.getsampwidth()) != (16000, 1, 2):
                raise ValueError("Expected 16 kHz mono PCM")
            seconds = len(reader.readframes(193600)) / 32000
    except Exception as exc:
        raise HTTPException(422, "Cannot decode this recording. Try a WAV or WebM file.") from exc
    if not 3 <= seconds <= 12:
        raise HTTPException(422, "Record between 3 and 12 seconds of clear speech.")

    with _lock:
        try:
            result = stt_provider.transcribe_sync(wav, language)
            if result.is_mock:
                raise RuntimeError("Real local transcription is required")
        except Exception as exc:
            log.exception("Local consent transcription unavailable")
            raise HTTPException(503, "The local consent transcription model is unavailable.") from exc
        if _words(result.text) != _words(PHRASES[language]):
            raise HTTPException(422, "The recording must contain the displayed consent phrase. Please try again.")
        sample_path.write_bytes(wav)
        try:
            prompt = _engine().create_voice_clone_prompt(ref_audio=str(sample_path), ref_text=result.text)
            prompt.save(str(prompt_path))
        except Exception as exc:
            log.exception("OmniVoice enrollment failed")
            raise HTTPException(503, "OmniVoice could not create the clone. Check the local model and runtime.") from exc
    return wav, seconds


def preview(prompt_path: str, text: str, language: str) -> bytes:
    with _lock:
        try:
            import soundfile
            from omnivoice import VoiceClonePrompt
            engine = _engine()
            prompt = VoiceClonePrompt.load(prompt_path)
            audio = engine.generate(text=text, language=language, voice_clone_prompt=prompt)[0]
            if not len(audio):
                raise ValueError("Empty synthesis")
            output = io.BytesIO()
            soundfile.write(output, audio, engine.sampling_rate, format="WAV", subtype="PCM_16")
            return output.getvalue()
        except Exception as exc:
            log.exception("OmniVoice preview failed")
            raise HTTPException(503, "OmniVoice could not generate a preview. Check the local model and runtime.") from exc
