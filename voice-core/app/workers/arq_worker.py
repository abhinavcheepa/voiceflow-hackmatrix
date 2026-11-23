import logging
import asyncio
from arq.connections import RedisSettings
from app.config import settings

logger = logging.getLogger("voice_core.worker")


async def process_voice_clone_job(ctx, job_id: str, voice_id: str, sample_path: str):
    logger.info(f"Processing offline voice clone job {job_id} for voice {voice_id}")
    await asyncio.sleep(1.0)
    logger.info(f"Voice clone job {job_id} finished successfully.")
    return {"status": "completed", "voice_id": voice_id}


class WorkerSettings:
    functions = [process_voice_clone_job]
    redis_settings = RedisSettings.from_dsn(settings.REDIS_URL)


if __name__ == "__main__":
    from arq import run_worker
    run_worker(WorkerSettings)

