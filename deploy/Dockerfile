FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY uv.lock deploy/hub_requirements.py ./
RUN python hub_requirements.py > /tmp/hub-requirements.txt && \
    pip install --no-cache-dir --only-binary=:all: --require-hashes -r /tmp/hub-requirements.txt && \
    pip check
COPY src/libsync/ /app/libsync/
USER 1000:1000
CMD ["python", "-B", "-m", "libsync.catalog"]
