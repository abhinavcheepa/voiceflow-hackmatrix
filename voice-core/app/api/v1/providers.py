from fastapi import APIRouter
from app.providers.tts_router import TTSRouter

router = APIRouter(tags=["Providers"])
tts_router = TTSRouter()


@router.get("/providers")
async def get_providers():
    return {
        "stt": [
            {
                "name": "faster-whisper",
                "type": "self_hosted",
                "status": "HEALTHY",
                "circuit": "CLOSED"
            }
        ],
        "tts": [
            {
                "name": name,
                "type": "managed_api" if name != "chatterbox_gpu" else "self_hosted",
                "circuit": breaker.state,
                "failures": breaker.failure_count
            }
            for name, breaker in tts_router.breakers.items()
        ]
    }

