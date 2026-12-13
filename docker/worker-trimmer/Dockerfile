FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY apps/worker-trimmer /app/apps/worker-trimmer

ENTRYPOINT ["python", "/app/apps/worker-trimmer/main.py"]
