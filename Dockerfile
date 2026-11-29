FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 CHANGEFLOW_ROOT=/app
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install -r requirements.txt
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-deps .
COPY configs ./configs
COPY data ./data
COPY scripts ./scripts

RUN useradd -m app && mkdir -p /app/reports /app/.cache && chown -R app /app
USER app
EXPOSE 8000 8001
CMD ["uvicorn", "changeflow.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
