# ---------------------------------------------------------------------------
# Backend Dockerfile — builds the FastAPI + Uvicorn API server.
#
# WHY python:3.11-slim?
#   The slim variant strips documentation and test files from the base image,
#   keeping the final image smaller. We don't need those extras at runtime.
# ---------------------------------------------------------------------------
FROM python:3.11-slim

# All subsequent commands run from /app inside the container.
WORKDIR /app

# libpq-dev is the C header/library required by psycopg2 (PostgreSQL adapter).
# --no-install-recommends prevents apt from pulling in unneeded packages.
# Cleaning the apt cache in the same layer keeps the image size small.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements first, before copying the rest of the source code.
# Docker caches each layer; installing dependencies in a separate layer means
# that as long as requirements.txt hasn't changed, this expensive step is
# skipped on rebuilds and only the changed source code layer is re-built.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy the rest of the API project into the container.
COPY . .

# Document that the app listens on port 8000 (does not actually publish it;
# that is done in docker-compose.yml with the ports mapping).
EXPOSE 8000

# The FastAPI lifespan initializes the existing PostgreSQL/pgvector schema
# before requests are accepted. Celery handles long-running ingestion work.
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
