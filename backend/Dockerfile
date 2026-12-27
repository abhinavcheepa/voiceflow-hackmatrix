# VoiceGuru AI Backend Dockerfile
FROM python:3.11-slim

# Prevent python from writing pyc files and buffering stdout/stderr
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DB_PATH=/data/voiceflow.db \
    RECORDINGS_DIR=/data/recordings \
    PORT=8000

# Install ffmpeg for audio processing / stitching and curl for healthchecks
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libsndfile1 \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Create non-root user
RUN groupadd -g 10001 appuser && \
    useradd -u 10001 -g appuser -s /bin/bash -m appuser

WORKDIR /app

# Install python dependencies
COPY requirements.txt requirements-test.txt ./
# LIGHT=1 (Railway's free 512 MB server): leave out voice cloning and the local AI models; the app runs without them.
ARG LIGHT=
RUN if [ -n "$LIGHT" ]; then sed -i -E '/^(torch|librosa|omnivoice|transformers|faster-whisper|fastembed)/d' requirements.txt requirements-test.txt; fi
RUN pip install --no-cache-dir --default-timeout=300 --retries 10 -r requirements.txt -r requirements-test.txt

# Directory for persistent SQLite storage and application recordings/clones
RUN mkdir -p /data /data/recordings /data/clones /app/clones && \
    chown -R appuser:appuser /app /data

# Copy application source code (excluding .env via .dockerignore)
COPY --chown=appuser:appuser . .

USER appuser

EXPOSE 8000

# Run uvicorn with a SINGLE worker.
# Architecture note: The SSE broadcaster and background job worker are in-memory.
# Running multiple uvicorn workers would split SSE connections across processes.
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
