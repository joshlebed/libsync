FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir 'psycopg[binary]>=3.2,<4' 'mutagen>=1.47,<2' 'pillow>=12,<13'
WORKDIR /app
COPY src/libsync/ /app/libsync/
USER 1000:1000
CMD ["python", "-B", "-m", "libsync.catalog"]
