FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr poppler-utils \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY policies policies
COPY evals evals
COPY tests tests
ENV OMP_THREAD_LIMIT=1 WORKERS=1
ENV DATABASE_PATH=/data/starr.db FILES_DIR=/data/files OCR_CACHE_DIR=/data/ocr_cache PAGE_CACHE_DIR=/data/pages
RUN mkdir -p /data
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
