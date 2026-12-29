FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr tesseract-ocr-eng libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --upgrade pip && pip install -r backend/requirements.txt
COPY . .
RUN mkdir -p /var/data

ENV DATABASE_URL=sqlite:////var/data/medintel.db \
    STORE_REPORTS=false \
    STORE_CONVERSATIONS=false

EXPOSE 8000
CMD ["sh", "-c", "uvicorn backend.app_v2:app --host 0.0.0.0 --port ${PORT:-8000}"]
