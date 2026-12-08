# CalDAV for phones: Radicale with storage and login plugins that use the
# kanban board in the same pod (board/dav.py). CI
# (.github/workflows/dav-image.yml) publishes it as
# ghcr.io/jurrebuunk/hgd1-hermes-dav:$(cat VERSION).
FROM python:3.14.10-alpine@sha256:5862d971d1f0ae26b258cefa4e893556b1d3aba81bd2ff30888704ad378bab67
LABEL org.opencontainers.image.source="https://github.com/jurrebuunk/hgd1-hermes" \
      org.opencontainers.image.description="CalDAV (Radicale) for the kanban board of the Hermes agents on hgd1"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app
RUN pip install --no-cache-dir radicale==3.9.3
COPY radicale_kanban /app/radicale_kanban
COPY config /etc/radicale/config
USER 10000:10000
EXPOSE 5232
ENTRYPOINT ["python3", "-m", "radicale", "--config", "/etc/radicale/config"]
