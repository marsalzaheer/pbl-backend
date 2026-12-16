FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
ENV PORT=8000 OUTBOX_DIR=/tmp/outbox
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:asgi_app --host 0.0.0.0 --port ${PORT}"]
