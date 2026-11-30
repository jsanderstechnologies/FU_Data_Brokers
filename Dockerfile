FROM python:3.12-slim

ARG UPSTREAM_REPO=https://github.com/gary23w/f-ck_data_brokers.git
ARG UPSTREAM_REF=main
ARG UPSTREAM_SHA=unknown

LABEL org.opencontainers.image.title="FU_Data_Brokers" \
      org.opencontainers.image.description="Dockerized web interface and scheduler for f*ck_data_brokers.py" \
      org.opencontainers.image.url="https://github.com/jsanderstechnologies/FU_Data_Brokers" \
      org.opencontainers.image.source="https://github.com/jsanderstechnologies/FU_Data_Brokers" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.vendor="jsanderstechnologies" \
      com.fu_data_brokers.upstream.repo="${UPSTREAM_REPO}" \
      com.fu_data_brokers.upstream.ref="${UPSTREAM_REF}" \
      com.fu_data_brokers.upstream.sha="${UPSTREAM_SHA}"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data \
    FDB_HOME=/data/fdb \
    FDB_UPSTREAM_DIR=/app/upstream \
    HOST=0.0.0.0 \
    PORT=8080 \
    TZ=UTC

RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates tzdata gosu \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 1000 --shell /usr/sbin/nologin appuser

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

# UPSTREAM_SHA ensures Docker Buildx refreshes this layer whenever upstream updates
RUN echo "Cloning ${UPSTREAM_REPO} (${UPSTREAM_REF}, sha=${UPSTREAM_SHA})" \
    && git clone --depth 1 --branch "${UPSTREAM_REF}" "${UPSTREAM_REPO}" /app/upstream \
    && rm -rf /app/upstream/.git

COPY app /app/app
COPY entrypoint.sh /app/entrypoint.sh

# Normalize line endings in case built from a Windows checkout
RUN sed -i 's/\r$//' /app/entrypoint.sh \
    && chmod +x /app/entrypoint.sh \
    && mkdir -p /data/fdb \
    && chown -R appuser:appuser /app /data

EXPOSE 8080
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8080\")}/health', timeout=3)" || exit 1

ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["python", "-m", "app.server"]
