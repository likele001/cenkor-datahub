# Cenkor DataHub 后端镜像（api / scheduler / worker 共用）
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl tzdata ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install -r /app/backend/requirements.txt

COPY backend /app/backend
COPY scripts /app/scripts
COPY dbt /app/dbt
COPY VERSION /app/VERSION
COPY deploy/shared /app/deploy/shared

WORKDIR /app/backend
EXPOSE 8610

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8610"]
