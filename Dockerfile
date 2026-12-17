# Multi-stage production build for BHIV QCG v2.0
# Stage 1: Builder
FROM python:3.11-slim AS builder

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# Stage 2: Production Runtime
FROM python:3.11-slim AS production

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH"

WORKDIR /app

# Install runtime dependencies (curl for healthchecks, libgomp1 for Qiskit Aer OpenMP)
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/*

# Create non-root user
RUN groupadd -r tantra && useradd -r -g tantra tantra

# Copy isolated Python virtualenv (avoids merging over /usr/local/bin in overlayfs)
COPY --from=builder --chown=tantra:tantra /opt/venv /opt/venv

# Copy application code
COPY --chown=tantra:tantra . .

# Ensure logs directory and writable permissions for non-root user
RUN mkdir -p /app/logs && chown -R tantra:tantra /app

USER tantra

EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=10s --start-period=20s --retries=3 \
    CMD curl -f http://localhost:8080/health/live || exit 1

CMD ["sh", "-c", "mkdir -p /app/logs && exec uvicorn web_server:app --host ${HOST:-0.0.0.0} --port ${PORT:-8080} --workers ${WORKERS:-2} --timeout-keep-alive 65"]
