# Sentinel-AI — distroless multi-stage Docker image.
# Builder: full Python 3.13-slim with build tools.
# Runtime: distroless (gcr.io/distroless/python3-debian12:nonroot) —
# no shell, no package manager, non-root user. Minimal attack surface.

# ─── Builder ────────────────────────────────────────────────────────────────
FROM python:3.13-slim AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /opt/sentinel

# System build deps
RUN apt-get update -qq \
 && apt-get install -y --no-install-recommends \
        build-essential \
 && rm -rf /var/lib/apt/lists/*

# Install dependencies into a venv at /opt/venv (copied to runtime layer)
COPY pyproject.toml ./
RUN python -m venv /opt/venv \
 && /opt/venv/bin/pip install --upgrade pip \
 && /opt/venv/bin/pip install --no-cache-dir \
        fastapi uvicorn[standard] pydantic pydantic-settings \
        sqlalchemy "psycopg[binary]" \
        google-api-python-client google-auth-oauthlib google-auth-httplib2 \
        openai httpx python-json-logger prometheus-client slowapi tenacity \
        python-dotenv

# Copy app code
COPY sentinel ./sentinel

# ─── Runtime (slim, non-root) ───────────────────────────────────────────────
# Note: tried distroless first but its python3-debian12 is Python 3.11 and
# our code requires 3.13. python:3.13-slim is the next-best hardened choice.
FROM python:3.13-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# Create non-root user (uid 65532 matches distroless convention)
RUN groupadd -r -g 65532 nonroot && useradd -r -u 65532 -g nonroot -m -d /home/nonroot nonroot

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /opt/sentinel/sentinel /app/sentinel

ENV PYTHONPATH=/app \
    PATH=/opt/venv/bin:$PATH

EXPOSE 8097

USER nonroot

ENTRYPOINT ["/opt/venv/bin/python", "-m", "uvicorn", \
            "sentinel.api.main_runner:app", \
            "--host", "0.0.0.0", "--port", "8097"]
