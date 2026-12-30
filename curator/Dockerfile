# The weekly curator Cloud Run Job. Build it from the repository root: docker build -f curator/Dockerfile .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
RUN pip install --no-cache-dir pillow==11.2.1

COPY collect.py review.py storage.py curate.py sources.json ./

USER 65532:65532
ENTRYPOINT ["python3", "/app/curate.py", "--yes"]
