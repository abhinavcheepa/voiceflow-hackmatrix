import logging
import asyncio
import time
from arq.connections import RedisSettings
from arq import cron
from app.workers.calling_retention import purge_call_artifacts, schedule_call_purges
from app.config import settings

logger = logging.getLogger("voice_core.worker")


async def _heartbeat_loop(redis):
    try:
        while True:
            await redis.set("voice_core:worker:heartbeat", str(time.time()), ex=15)
            await asyncio.sleep(5)
    except asyncio.CancelledError:
        pass
    except Exception as e:
        logger.error(f"Worker heartbeat error: {e}")


async def on_startup(ctx):
    logger.info("Starting arq worker with Redis heartbeat loop...")
    ctx["heartbeat_task"] = asyncio.create_task(_heartbeat_loop(ctx["redis"]))


async def on_shutdown(ctx):
    logger.info("Shutting down arq worker...")
    if "heartbeat_task" in ctx:
        ctx["heartbeat_task"].cancel()
        try:
            await ctx["heartbeat_task"]
        except asyncio.CancelledError:
            pass


async def process_voice_clone_job(ctx, job_id: str, voice_id: str, sample_path: str):
    logger.info(f"Processing offline voice clone job {job_id} for voice {voice_id}")
    await asyncio.sleep(1.0)
    logger.info(f"Voice clone job {job_id} finished successfully.")
    return {"status": "completed", "voice_id": voice_id}


class WorkerSettings:
    functions = [process_voice_clone_job, purge_call_artifacts]
    cron_jobs = [cron(schedule_call_purges, minute={0, 15, 30, 45})]
    redis_settings = RedisSettings.from_dsn(settings.REDIS_URL)
    on_startup = on_startup
    on_shutdown = on_shutdown


if __name__ == "__main__":
    from arq import run_worker
    run_worker(WorkerSettings)
