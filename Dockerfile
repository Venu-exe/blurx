# BlurX production image: Python + OpenCV + Tesseract.
# The image is self-contained, so any Docker host can run the workbench 24/7.
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    BLURX_DATA_DIR=/data \
    BLURX_WEB_HOST=0.0.0.0 \
    PORT=8000

# Tesseract plus the English traineddata. Extra languages can be added by
# installing e.g. tesseract-ocr-deu and setting BLURX_OCR_LANGUAGES.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        tesseract-ocr \
        tesseract-ocr-eng \
        libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY blurx ./blurx

RUN pip install --no-cache-dir ".[serve]" \
    && python -m blurx doctor >/dev/null 2>&1 || true

RUN useradd --create-home --uid 10001 blurx \
    && mkdir -p /data \
    && chown -R blurx:blurx /data /app

USER blurx
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=45s --retries=3 \
    CMD python -c "import os,urllib.request;urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8000')+'/healthz').read()"

CMD ["sh", "-c", "exec gunicorn --bind 0.0.0.0:${PORT:-8000} --workers ${WEB_CONCURRENCY:-2} --threads 4 --timeout 300 --graceful-timeout 30 blurx.web.wsgi:app"]
