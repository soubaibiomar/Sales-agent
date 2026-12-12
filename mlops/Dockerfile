FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    POETRY_VERSION=2.1.2 \
    POETRY_VIRTUALENVS_CREATE=false \
    POETRY_NO_INTERACTION=1

WORKDIR /app/mlops

RUN apt-get update && apt-get install -y --no-install-recommends curl git \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir "poetry==${POETRY_VERSION}"

COPY pyproject.toml poetry.lock README.md ./
COPY src ./src
COPY feature_repo ./feature_repo

RUN poetry install --only main --no-interaction --no-ansi \
    && useradd --create-home --uid 10001 mlops \
    && mkdir -p /app/mlops/data/raw /app/mlops/data/processed /app/mlops/mlruns /app/mlops/state /app/mlops/reports /app/mlops/feature_repo/data \
    && chown -R mlops:mlops /app/mlops

USER mlops

EXPOSE 8090

HEALTHCHECK --interval=15s --timeout=5s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8090/health || exit 1

CMD ["uvicorn", "selia_mlops.serving.app:app", "--host", "0.0.0.0", "--port", "8090"]
