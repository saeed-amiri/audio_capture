FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    GRADIO_SERVER_NAME=0.0.0.0 \
    GRADIO_ANALYTICS_ENABLED=False

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg nodejs \
    && rm -rf /var/lib/apt/lists/*

COPY docker/ui-gradio/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r /tmp/requirements.txt

COPY config /app/config
COPY apps/worker-discovery /app/apps/worker-discovery
COPY apps/worker-download /app/apps/worker-download
COPY apps/worker-trimmer /app/apps/worker-trimmer
COPY apps/worker-convert /app/apps/worker-convert
COPY apps/worker-transcript /app/apps/worker-transcript
COPY apps/worker-metadata /app/apps/worker-metadata
COPY apps/ui-gradio /app/apps/ui-gradio

EXPOSE 7860

CMD ["python", "/app/apps/ui-gradio/app.py"]
