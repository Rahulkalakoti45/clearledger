FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1
# Reads photos and scans of invoices.
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr \
  && rm -rf /var/lib/apt/lists/*
WORKDIR /app
# Exact versions, so that a rebuild cannot bring surprises. See requirements.lock.
COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir --no-deps -e .
COPY web ./web
COPY eval ./eval
RUN useradd --system app
USER app
EXPOSE 8000
# Hosting platforms (Render, Railway, Fly) pass the port in $PORT.
CMD ["sh", "-c", "clearledger serve --host 0.0.0.0 --port ${PORT:-8000}"]
