# syntax=docker/dockerfile:1.7
# One image, three roles: interactive agent, scripted demo, live architecture view.
FROM python:3.12-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    CRM_VAR_DIR=/data

WORKDIR /app

# The core is standard-library only. The LLM SDK is optional; without credentials the agent runs fully offline.
# Default image can talk to Amazon Bedrock (adds boto3). For a slimmer direct-API-only image:
#   docker build --build-arg LLM_PKG="anthropic>=1.0" .
ARG LLM_PKG="anthropic[bedrock]>=1.0"
RUN pip install "${LLM_PKG}"

# Run as an unprivileged user; /data holds the DB, sessions, outbox and trace.
RUN useradd --create-home --uid 10001 crm && mkdir -p /data && chown crm:crm /data
COPY --chown=crm:crm crm_agent ./crm_agent
COPY --chown=crm:crm docs ./docs
USER crm
VOLUME ["/data"]
EXPOSE 8765

# Cheap liveness probe: the package imports and the tool registry builds.
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD python -c "from crm_agent.tools import build_registry; build_registry()" || exit 1

ENTRYPOINT ["python", "-m", "crm_agent"]
CMD ["chat"]
