FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    BTH_DATA_DIR=/data \
    HF_HOME=/data/hf_cache \
    BTH_VIENEU_LOCAL_THREADS=4

WORKDIR /app

# Phông Unicode hỗ trợ tiếng Việt cho dịch PDF tại chỗ + FFmpeg & libsndfile1 cho Sách nói & Clone Giọng nội bộ (VieNeu-TTS ONNX)
RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-liberation2 ffmpeg libsndfile1 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN set -e; \
    ok=0; \
    for i in 1 2 3 4 5; do \
        if pip install --cache-dir /tmp/pip-cache --retries 10 --timeout 120 --progress-bar off -r requirements.txt; then \
            ok=1; break; \
        fi; \
        echo "pip attempt $i failed, retrying in 3s..."; \
        sleep 3; \
    done; \
    rm -rf /tmp/pip-cache; \
    test "$ok" -eq 1

COPY backend ./backend
COPY frontend ./frontend

RUN useradd --create-home --uid 1000 app \
    && mkdir -p /data \
    && chown -R app:app /data /app
USER app

VOLUME ["/data"]
EXPOSE 8088

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8088/api/ping', timeout=4)" || exit 1

CMD ["python", "-m", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8088", "--proxy-headers", "--forwarded-allow-ips", "*"]
