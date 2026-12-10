ARG PYTHON_BASE=python:3.12-slim-bookworm@sha256:1475c4f5b6bcb7d35e57661d6f5d7429ec4041275633c15f2b49350ac898276d
FROM ${PYTHON_BASE}
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl procps ripgrep && rm -r /var/lib/apt/lists/*
COPY deps/ /usr/local/lib/python3.12/site-packages/
COPY --chown=10001:10001 gateway/ /opt/agentscope-gateway/
COPY --chown=10001:10001 workspace/ /workspace/
ENV HOME=/tmp PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10001:10001
WORKDIR /workspace
