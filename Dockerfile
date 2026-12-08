FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY triage triage
COPY shop shop
COPY runbooks runbooks
COPY fixtures fixtures
USER 65532
EXPOSE 7860
CMD ["sh", "-c", "exec uvicorn triage.api:app --host 0.0.0.0 --port ${PORT:-7860}"]
