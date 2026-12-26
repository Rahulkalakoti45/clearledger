FROM python:3.12-slim
# Run from src: nothing to build, so nothing unchecked is downloaded for it.
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app/src
# Reads photos and scans of invoices.
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr \
  && rm -rf /var/lib/apt/lists/*
WORKDIR /app
# Exact versions, each checked against its known fingerprint. See `make lock`.
COPY requirements.lock ./
RUN pip install --no-cache-dir --no-deps --require-hashes -r requirements.lock
COPY src ./src
COPY web ./web
COPY eval ./eval
RUN useradd --system app
USER app
EXPOSE 8000
# Hosting platforms (Render, Railway, Fly) pass the port in $PORT.
CMD ["sh", "-c", "exec python -m clearledger.cli serve --host 0.0.0.0 --port ${PORT:-8000}"]
