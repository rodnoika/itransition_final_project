# API container for the public demo: FastAPI + a read-only copy of the Gold warehouse.
# Build from the repository root (the assistant also indexes README.md, docs/ and fabric/):
#   docker build -t nyc-analytics-api .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    READ_ONLY=true \
    DATA_BACKEND=local \
    PORT=8000

WORKDIR /app

# WITH_FABRIC=1 adds the drivers for DATA_BACKEND=fabric (Fabric Warehouse over Entra ID).
ARG WITH_FABRIC=0
COPY backend/requirements-api.txt backend/
RUN pip install -r backend/requirements-api.txt \
 && if [ "$WITH_FABRIC" = "1" ]; then pip install "mssql-python>=1.18" "azure-identity>=1.27"; fi

COPY backend/src backend/src
COPY backend/data backend/data
COPY README.md ./
COPY docs docs
COPY fabric/README.md fabric/
COPY fabric/warehouse fabric/warehouse

RUN useradd --create-home app && chown -R app /app
USER app

EXPOSE 8000
CMD ["sh", "-c", "uvicorn app:app --app-dir backend/src --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
