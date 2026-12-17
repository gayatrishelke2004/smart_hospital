# syntax=docker/dockerfile:1.7
# One image for every agent service, the orchestrator and the MCP servers.
#   docker build -f agents/Dockerfile -t agents .
#   run with APP_MODULE=agents.concierge.app:app | agents.orchestrator.app:app | agents.mcp_servers.servers:app
FROM python:3.11-slim AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /build
COPY constraints.txt ./
COPY common ./common
COPY agents/requirements.txt ./requirements.txt
RUN python -m venv /opt/venv && /opt/venv/bin/pip install -c constraints.txt "./common[all]" -r requirements.txt

FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/opt/venv/bin:$PATH" PYTHONPATH=/srv \
    KNOWLEDGE_DIR=/srv/data/knowledge APP_MODULE=agents.orchestrator.app:app
RUN groupadd --system app && useradd --system --gid app --uid 10001 --no-create-home app
WORKDIR /srv
COPY --from=build /opt/venv /opt/venv
COPY agents ./agents
COPY data/knowledge ./data/knowledge
RUN rm -rf agents/tests agents/evaluation/datasets
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)" || exit 1
CMD ["sh", "-c", "exec uvicorn \"$APP_MODULE\" --host 0.0.0.0 --port 8000 --proxy-headers --no-access-log"]
