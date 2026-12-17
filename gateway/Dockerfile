# syntax=docker/dockerfile:1.7
# Local stand-in for Azure API Management.  docker build -f gateway/Dockerfile .
FROM python:3.11-slim AS build
ENV PIP_NO_CACHE_DIR=1
WORKDIR /build
COPY constraints.txt ./
COPY common ./common
RUN python -m venv /opt/venv && /opt/venv/bin/pip install -c constraints.txt "./common[otlp]"

FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/opt/venv/bin:$PATH"
RUN groupadd --system app && useradd --system --gid app --uid 10001 --no-create-home app
WORKDIR /srv
COPY --from=build /opt/venv /opt/venv
COPY gateway/app ./app
USER 10001
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
