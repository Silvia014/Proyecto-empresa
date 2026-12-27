FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock README.md ./
COPY src/ ./src/
COPY services/ ./services/
COPY mcps/ ./mcps/
COPY data/ ./data/
COPY alembic.ini ./

RUN uv sync --frozen --no-dev
RUN groupadd -g 10001 brasaland && useradd -m -u 10001 -g brasaland brasaland \
    && chmod -R g+rX /app/services /app/src /app/mcps /app/data \
    && chgrp -R brasaland /app/services /app/src /app/mcps /app/data \
    && install -d -o brasaland -g brasaland -m 0700 /app/.local /app/data/eval /app/data/raw/rfp-intake

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH="/app:/app/services/api"

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--app-dir", "/app/services/api", "--host", "0.0.0.0", "--port", "8000", "--reload"]
