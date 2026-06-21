# ── Search Typeahead System — runtime image ───────────────────────────────
# Lean image: only the FastAPI runtime deps. The dataset (120k queries) is
# generated and ingested into SQLite automatically on first startup, into
# /app/data (mount a volume there to persist it across restarts).
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Install dependencies first so this layer caches across code changes.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Application code (generated CSV/DB are intentionally NOT copied — see
# .dockerignore — they are built at runtime).
COPY backend ./backend
COPY frontend ./frontend
COPY data/generate_dataset.py ./data/generate_dataset.py

# Run as a non-root user; ensure the data dir is writable for the dataset + DB.
RUN useradd --create-home appuser \
    && mkdir -p /app/data \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

# Liveness probe using the stdlib (no curl in the slim image).
HEALTHCHECK --interval=30s --timeout=4s --start-period=25s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health').status==200 else 1)"

CMD ["uvicorn", "backend.app:app", "--host", "0.0.0.0", "--port", "8000"]
