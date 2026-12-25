# IndicVoice Synthesis Service Dockerfile (Phase 7)
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    INDIC_TTS_HOST=0.0.0.0 \
    INDIC_TTS_PORT=8300

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libsndfile1 \
    curl \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd -g 10001 appuser && \
    useradd -u 10001 -g appuser -s /bin/bash -m appuser

WORKDIR /app

COPY requirements.txt /app/requirements.txt
COPY service/requirements.txt /app/service/requirements.txt
RUN pip install --no-cache-dir --default-timeout=300 --retries 10 \
    -r /app/requirements.txt -r /app/service/requirements.txt

COPY --chown=appuser:appuser indic_tts /app/indic_tts
COPY --chown=appuser:appuser configs /app/configs
COPY --chown=appuser:appuser service /app/service
COPY --chown=appuser:appuser ATTRIBUTION.md /app/ATTRIBUTION.md

RUN mkdir -p /app/data/eval /app/checkpoints && \
    chown -R appuser:appuser /app

USER appuser

EXPOSE 8300

CMD ["uvicorn", "service.app:get_app", "--factory", "--host", "0.0.0.0", "--port", "8300", "--workers", "1"]

