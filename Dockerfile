FROM debian:12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends qbittorrent-nox python3 tzdata ca-certificates \
 && rm -rf /var/lib/apt/lists/*

COPY app/ /app/

ENV STATE_DIR=/config/panel CARDS_DIR=/config/cards QBIT_PROFILE=/config/qbt DATA_DIR=/data PORT=8000 PYTHONUNBUFFERED=1
VOLUME ["/config", "/data"]
EXPOSE 8000 51413 51413/udp
HEALTHCHECK --interval=60s --timeout=10s \
  CMD python3 -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/favicon.svg' % os.environ['PORT'])"
ENTRYPOINT ["/app/entrypoint.sh"]
