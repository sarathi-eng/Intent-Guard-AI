FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

RUN addgroup --system --gid 10001 app \
    && adduser --system --uid 10001 --ingroup app --home /home/app app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY --chown=app:app app /app/app
COPY --chown=app:app tests /app/tests

EXPOSE 8002

USER app

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port 8002 --workers ${UVICORN_WORKERS:-1}"]
