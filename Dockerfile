
FROM python:3.11-slim AS builder
WORKDIR /build
COPY requirements.txt .
RUN python -m venv /opt/venv && \
    /opt/venv/bin/pip install --no-cache-dir -r requirements.txt


FROM python:3.11-slim

RUN useradd --create-home --shell /bin/bash --uid 10001 app
USER 10001
WORKDIR /home/app

COPY --from=builder /opt/venv /opt/venv
COPY --chown=10001:10001 src/ ./src/

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

ENTRYPOINT ["python", "src/tagger.py"]
