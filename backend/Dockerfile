FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

COPY backend/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY backend /app/backend
COPY db /app/db

RUN groupadd -g 10001 -r labmanager && useradd -u 10001 -g 10001 -r -s /sbin/nologin labmanager \
    && mkdir -p /var/lib/labmanager/license /var/lib/labmanager/files \
    && chown -R 10001:10001 /app /var/lib/labmanager

USER 10001:10001

WORKDIR /app/backend

EXPOSE 8000

CMD ["sh", "-c", "alembic upgrade head && python -m app.core.seed && exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000"]
