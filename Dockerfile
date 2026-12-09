FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    AUTOPILOT_HOST=0.0.0.0 \
    PORT=8000

WORKDIR /app

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# Copy application source
COPY backend ./backend
COPY frontend ./frontend
COPY run.py .
COPY firestore.rules .

# Run as non-root user for container security
RUN useradd -m -u 10001 autopilot && \
    mkdir -p /app/data && \
    chown -R autopilot:autopilot /app
USER autopilot

ENV AUTOPILOT_DB_PATH=/app/data/autopilot.db

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health')" || exit 1

CMD ["python", "run.py"]
