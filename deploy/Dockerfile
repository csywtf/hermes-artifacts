FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ARTIFACTS_DATA_DIR=/data

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY artifactd ./artifactd

RUN useradd --system --uid 10001 --create-home artifactd \
    && mkdir -p /data && chown -R artifactd:artifactd /data /app
USER artifactd

VOLUME ["/data"]
EXPOSE 9132 9131

CMD ["python", "-m", "artifactd"]
