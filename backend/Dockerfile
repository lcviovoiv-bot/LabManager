FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

COPY backend/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY backend /app/backend
COPY db /app/db

RUN addgroup --system labmanager && adduser --system --ingroup labmanager labmanager \
    && mkdir -p /var/lib/labmanager/license /var/lib/labmanager/files \
    && chown -R labmanager:labmanager /app /var/lib/labmanager

USER labmanager

WORKDIR /app/backend

EXPOSE 8000

CMD ["sh", "-c", "alembic upgrade head && python -m app.core.seed && uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000"]
