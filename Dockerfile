FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv

COPY requirements.txt .
# playwright install fetches Chromium + its system libraries (headless browser for JavaScript careers pages)
RUN pip install --no-cache-dir -r requirements.txt \
 && playwright install --with-deps chromium \
 && rm -rf /var/lib/apt/lists/*

COPY app ./app
COPY data ./data

# Same image, two entry points:
#   review UI  (Cloud Run service)  -> default CMD below
#   daily run  (Cloud Run job)      -> python -m app.pipeline
CMD ["sh", "-c", "uvicorn app.web:app --host 0.0.0.0 --port ${PORT:-8080}"]
