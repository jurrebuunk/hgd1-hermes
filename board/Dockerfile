# The kanban board: the React page (web/, @flatwork-ui/react) built with node,
# served with the agents' merged boards by board.py on plain Python.
# CI (.github/workflows/board-image.yml) publishes it as
# ghcr.io/jurrebuunk/hgd1-hermes-board:$(cat VERSION).

FROM node:22.23.5-alpine@sha256:1314fb30ec37592d5845e5a160d522c0e680972aa534549940b8d73bde88481a AS web
WORKDIR /src
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run typecheck && npm test && npm run build

FROM python:3.14.10-alpine@sha256:5862d971d1f0ae26b258cefa4e893556b1d3aba81bd2ff30888704ad378bab67
LABEL org.opencontainers.image.source="https://github.com/jurrebuunk/hgd1-hermes" \
      org.opencontainers.image.description="Kanban board of the Hermes agents on hgd1"
ENV PYTHONDONTWRITEBYTECODE=1 DIST=/app/dist
# Local times (Europe/Amsterdam) for phones' iCalendar: zoneinfo needs the data.
RUN apk add --no-cache tzdata
COPY board.py people.py dav.py /app/
COPY --from=web /src/dist /app/dist
USER 10000:10000
EXPOSE 8080
ENTRYPOINT ["python3", "/app/board.py"]
